"""Find speech models in the Hugging Face cache, or download them from the source that works here.

huggingface.co is blocked in mainland China. Without HF_ENDPOINT the faster of it and
hf-mirror.com is tried first, then the other one.
"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core.utils import check_cancel, rprint
from network_check import measure_latency

OFFICIAL = "https://huggingface.co"
MIRROR = "https://hf-mirror.com"
# The official source is used without comparing when it answers this fast (seconds).
FAST_ENOUGH = 1.0

IGNORED_FILES = [".gitattributes", "README.md", "*.gguf", "*.h5", "*.msgpack", "*.onnx", "*.ot", "language_model/*", "onnx/*"]

# A process of its own: huggingface_hub reads its endpoint and transfer settings once, at import.
DOWNLOAD = """
import json
import sys
from huggingface_hub import HfApi, snapshot_download
repo = sys.argv[1]
token = None if sys.argv[2] == "official" else False
ignored = json.loads(sys.argv[3])
revision = sys.argv[4] or None
files = [item.rfilename for item in HfApi().model_info(repo, revision=revision, token=token).siblings]
if any(name.endswith(".safetensors") for name in files):
    ignored.append("pytorch_model*.bin")  # the same weights again
snapshot_download(repo, revision=revision, ignore_patterns=ignored, token=token)
"""


def _nonempty(path):
    return path.is_file() and path.stat().st_size > 0


def _has_weights(folder):
    folder = Path(folder)
    if not _nonempty(folder / "config.json"):
        return False
    for index in folder.glob("*.index.json"):
        try:
            shards = json.loads(index.read_text(encoding="utf-8"))["weight_map"]
        except (OSError, ValueError, TypeError, KeyError):
            return False
        return isinstance(shards, dict) and bool(shards) and all(
            isinstance(shard, str) and _nonempty(folder / shard) for shard in shards.values())
    return any(_nonempty(path)
               for pattern in ("*.safetensors", "*.bin") for path in folder.glob(pattern))


def _has_files(folder, required):
    folder = Path(folder)
    return _has_weights(folder) and all(_nonempty(folder / name) for name in required)


def cached_model(repo_id, required=(), revision=None):
    """Folder of a completely downloaded model, or None."""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    try:
        folder = snapshot_download(repo_id, revision=revision, local_files_only=True, ignore_patterns=IGNORED_FILES)
    except LocalEntryNotFoundError as exc:
        # The downloader skips duplicate PyTorch weights when safetensors are present.
        partial = getattr(exc, "snapshot_path", None)
        if not partial or not any(Path(partial).glob("*.safetensors")):
            return None
        try:
            folder = snapshot_download(repo_id, revision=revision, local_files_only=True,
                                       ignore_patterns=[*IGNORED_FILES, "pytorch_model*.bin"])
        except LocalEntryNotFoundError:
            return None
    return folder if _has_files(folder, required) else None


def endpoints(repo_id):
    """Sources in the order to try."""
    configured = os.environ.get("HF_ENDPOINT")
    if configured:
        return [configured.rstrip("/")]
    with ThreadPoolExecutor() as pool:
        official, mirror = pool.map(measure_latency, [f"{url}/api/models/{repo_id}" for url in (OFFICIAL, MIRROR)])
    return [OFFICIAL, MIRROR] if official <= max(FAST_ENOUGH, mirror) and official < float("inf") else [MIRROR, OFFICIAL]


def _download(repo_id, endpoint, revision=None):
    env = {**os.environ, "HF_ENDPOINT": endpoint}
    official = endpoint == OFFICIAL
    if not official:
        # A mirror must never inherit Hub credentials, including a saved CLI login.
        env.pop("HF_TOKEN", None)
        env.pop("HUGGING_FACE_HUB_TOKEN", None)
        env["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
        env["HF_HUB_DISABLE_XET"] = "1"  # Xet asks huggingface.co itself for permission
        env["HF_HUB_ENABLE_HF_TRANSFER"] = "0"
    process = subprocess.Popen([sys.executable, "-c", DOWNLOAD, repo_id, "official" if official else "mirror",
                                json.dumps(IGNORED_FILES), revision or ""], env=env)
    try:
        while process.poll() is None:
            check_cancel()
            time.sleep(0.5)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    return process.returncode == 0


def fetch_model(repo_id, required=(), revision=None):
    """Folder of the model; downloads it when it is not in the cache yet. revision: a commit, else the newest."""
    folder = cached_model(repo_id, required, revision)
    if folder:
        return folder
    for endpoint in endpoints(repo_id):
        rprint(f"[cyan]⬇️ Downloading {repo_id} from {endpoint}. This happens once.[/cyan]")
        if _download(repo_id, endpoint, revision):
            folder = cached_model(repo_id, required, revision)
            if folder:
                return folder
        rprint(f"[yellow]⚠️ {repo_id} could not be downloaded from {endpoint}[/yellow]")
    raise RuntimeError(f"The model {repo_id} could not be downloaded. Check your connection and try again; "
                       "files that are complete are kept. HF_ENDPOINT selects another source.")
