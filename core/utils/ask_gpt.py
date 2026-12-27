import copy
import codecs
import tempfile
from pathlib import Path
import os
import re
import json
import ipaddress
from functools import lru_cache
from threading import Lock
from urllib.parse import urlparse
import json_repair
from openai import OpenAI
from core.utils.config_utils import load_key
from core.utils.openrouter import openrouter_headers
from rich import print as rprint
from core.utils.decorator import except_handler

# ------------
# cache gpt response
# ------------

LOCK = Lock()
GPT_LOG_FOLDER = 'output/gpt_log'

MAX_LOGS = 16
MAX_ANSWERS = 4096
_answers = {}  # path -> (file version, first answers, partial index)


def _read_log(file):
    """Restore complete records from an interrupted final append, keeping the original."""
    path = Path(file)
    data = path.read_bytes()
    try:
        raw = data.decode("utf-8-sig").strip()
        entries = json.loads(raw) if raw else []
        if not isinstance(entries, list):
            raise ValueError(f"Expected a JSON array in {file}")
        return entries
    except (json.JSONDecodeError, UnicodeDecodeError):
        raw = codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=False).strip()
    if not raw.startswith("[") or raw.endswith("]"):
        raise ValueError(f"Invalid log in {file}")
    decoder = json.JSONDecoder()
    entries = []
    pos = 1
    while pos < len(raw):
        pos = json.decoder.WHITESPACE.match(raw, pos).end()
        try:
            item, end = decoder.raw_decode(raw, pos)
        except json.JSONDecodeError:
            if not raw[pos:].startswith("{") or re.search(r'},\s*{', raw[pos:]):
                raise ValueError(f"Corrupt log in {file}") from None
            break
        if not isinstance(item, dict):
            raise ValueError(f"Invalid log record in {file}")
        entries.append(item)
        pos = json.decoder.WHITESPACE.match(raw, end).end()
        if pos < len(raw) and raw[pos] != ",":
            raise ValueError(f"Invalid log separator in {file}")
        pos += 1
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".bak", delete=False) as backup:
        backup.write(data)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as repaired:
        repaired.write(json.dumps(entries, ensure_ascii=False, indent=4).encode())
    try:
        os.replace(repaired.name, path)
    finally:
        Path(repaired.name).unlink(missing_ok=True)
    return entries


def _index(file):
    version = _version(file)
    cached = _answers.pop(file, None)
    if cached is None or cached[0] != version:
        entries = _read_log(file) if version else []
        answers = {}
        for item in entries[:MAX_ANSWERS]:
            answers.setdefault((item["prompt"], item["resp_type"]), item["resp"])
        cached = _version(file), answers, len(entries) > MAX_ANSWERS
    if len(_answers) >= MAX_LOGS:
        del _answers[next(iter(_answers))]
    _answers[file] = cached
    return cached[1:]


def _version(file):
    try:
        stat = os.stat(file)
        return stat.st_ino, stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None

def _append_log(file, entry):
    """Add to the JSON list in place: rewriting it for every request takes longer the longer it gets."""
    text = json.dumps([entry], ensure_ascii=False, indent=4).encode('utf-8')
    if not os.path.exists(file):
        with open(file, 'wb') as f:
            f.write(text)
        return
    with open(file, 'rb+') as f:
        f.seek(max(0, f.seek(0, os.SEEK_END) - 64))
        start, tail = f.tell(), f.read()
        end = tail.rfind(b'}')
        if end >= 0 and tail[end + 1:].strip() == b']':
            f.seek(start + end + 1)
            f.write(b',' + text[1:])
        else:  # an empty list, a UTF-8 BOM from Notepad, or an interrupted empty file
            f.seek(0)
            raw = f.read().decode('utf-8-sig').strip()
            existing = json.loads(raw) if raw else []
            text = json.dumps([*existing, entry], ensure_ascii=False, indent=4).encode('utf-8')
            f.seek(0)
            f.write(text)
        f.truncate()

def _save_cache(model, prompt, resp_content, resp_type, resp, message=None, log_title="default"):
    with LOCK:
        file = os.path.abspath(os.path.join(GPT_LOG_FOLDER, f"{log_title}.json"))
        os.makedirs(os.path.dirname(file), exist_ok=True)
        answers, partial = _index(file)
        _append_log(file, {"model": model, "prompt": prompt, "resp_content": resp_content, "resp_type": resp_type, "resp": resp, "message": message})
        if not partial and len(answers) < MAX_ANSWERS:
            answers.setdefault((prompt, resp_type), copy.deepcopy(resp))
        else:
            partial = True
        _answers[file] = (_version(file), answers, partial)


def _load_cache(prompt, resp_type, log_title):
    with LOCK:
        file = os.path.abspath(os.path.join(GPT_LOG_FOLDER, f"{log_title}.json"))
        answers, partial = _index(file)
        key = (prompt, resp_type)
        if partial and key not in answers:
            for item in _read_log(file):
                if (item["prompt"], item["resp_type"]) == key:
                    return item["resp"]
        return copy.deepcopy(answers.get(key, False))

# ------------
# api key
# ------------

LOCAL_API_KEY = "not-needed"  # the OpenAI client refuses an empty key; local servers ignore it

def is_local_endpoint(base_url):
    """Ollama, LM Studio, vLLM... on this machine or the private network need no API key."""
    host = (urlparse(base_url if "//" in str(base_url) else f"//{base_url}").hostname or "").lower()
    if host in ("localhost", "host.docker.internal") or host.endswith((".local", ".localhost")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_unspecified

def get_api_key():
    key = load_key("api.key")
    if key:
        return key
    if is_local_endpoint(load_key("api.base_url")):
        return LOCAL_API_KEY
    raise ValueError("API key is not set")

# ------------
# base url
# ------------

def normalize_base_url(base_url):
    """Accept the forms people paste: with or without /v1, or the full chat completions URL."""
    base_url = str(base_url or "").strip()
    if 'ark' in base_url:
        return "https://ark.cn-beijing.volces.com/api/v3" # huoshan base url
    base_url = re.sub(r'/chat/completions/?$', '', base_url.rstrip('/'))
    if 'v1' not in base_url and not re.search(r'/v\d+$', base_url):  # e.g. .../api/paas/v4
        base_url = base_url.strip('/') + '/v1'
    return base_url

# ------------
# client
# ------------

@lru_cache(maxsize=4)
def _client(api_key, base_url):
    """One client per service: requests share its open connections."""
    headers = openrouter_headers(base_url)
    return OpenAI(api_key=api_key, base_url=base_url, **({"default_headers": headers} if headers else {}))

def get_client():
    return _client(get_api_key(), normalize_base_url(load_key("api.base_url")))

def list_models():
    """Names of the models that the configured service offers."""
    return sorted(model.id for model in get_client().with_options(timeout=10, max_retries=0).models.list())

# ------------
# parse json response
# ------------

def parse_json_response(resp_content):
    """Read the JSON object of a reply that may carry reasoning or prose around it."""
    text = re.sub(r'<think>.*?</think>', '', resp_content or '', flags=re.DOTALL | re.IGNORECASE)
    text = re.split(r'</think>', text, flags=re.IGNORECASE)[-1]  # opening tag cut off by the server
    text = re.sub(r'<think>.*', '', text, flags=re.DOTALL | re.IGNORECASE)  # reasoning never closed
    blocks = re.findall(r'```(?:json)?[ \t]*\n(.*?)```', text, flags=re.DOTALL | re.IGNORECASE)
    candidates = [block for block in reversed(blocks) if '{' in block] + [text]
    resp = None
    for candidate in candidates:
        resp = json_repair.loads(candidate)
        if isinstance(resp, list):  # prose with several braces: the answer is the last object
            resp = next((item for item in reversed(resp) if isinstance(item, dict)), resp)
        if isinstance(resp, dict) and resp:
            return resp
    raise ValueError(f"❎ API response is not a JSON object: {str(resp_content)[:200]!r}")

# ------------
# ask gpt once
# ------------

@except_handler("GPT request failed", retry=5)
def ask_gpt(prompt, resp_type=None, valid_def=None, log_title="default", *, use_cache=True):
    get_api_key()  # a missing key is reported even when the answer is cached
    # check cache
    cached = _load_cache(prompt, resp_type, log_title) if use_cache else None
    if cached:
        rprint("use cache response")
        return cached

    model = load_key("api.model")
    response_format = {"type": "json_object"} if resp_type == "json" and load_key("api.llm_support_json") else None

    messages = [{"role": "user", "content": prompt}]

    params = dict(
        model=model,
        messages=messages,
        timeout=300
    )
    if response_format is not None:
        params["response_format"] = response_format
    resp_raw = get_client().chat.completions.create(**params)

    # process and return full result
    resp_content = resp_raw.choices[0].message.content
    if resp_type == "json":
        try:
            resp = parse_json_response(resp_content)
        except ValueError as e:
            _save_cache(model, prompt, resp_content, resp_type, None, log_title="error", message=str(e))
            raise
    else:
        resp = resp_content
    
    # check if the response format is valid
    if valid_def:
        valid_resp = valid_def(resp)
        if valid_resp['status'] != 'success':
            _save_cache(model, prompt, resp_content, resp_type, resp, log_title="error", message=valid_resp['message'])
            raise ValueError(f"❎ API response error: {valid_resp['message']}")

    if use_cache:
        _save_cache(model, prompt, resp_content, resp_type, resp, log_title=log_title)
    return resp


if __name__ == '__main__':
    from rich import print as rprint
    
    result = ask_gpt("""test respond ```json\n{\"code\": 200, \"message\": \"success\"}\n```""", resp_type="json")
    rprint(f"Test json output result: {result}")
