from ruamel.yaml import YAML
import copy
import errno
import os
from pathlib import Path
import tempfile
import shutil
import threading
import unicodedata

CONFIG_PATH = 'config.yaml'
lock = threading.Lock()

yaml = YAML()
yaml.preserve_quotes = True
_parsed = (None, None)  # (version of the file, its content)

# -----------------------
# load & update config
# -----------------------

def _read():
    with open(CONFIG_PATH, 'r', encoding='utf-8') as file:
        return yaml.load(file)

def _read_cached():
    """The parsed file, parsed again only after it changed. One page load asks for dozens of keys."""
    global _parsed
    stat = os.stat(CONFIG_PATH)
    version = (os.path.abspath(CONFIG_PATH), stat.st_mtime_ns, stat.st_size)
    if _parsed[0] != version:
        _parsed = (version, _read())
    return _parsed[1]

def _write(data):
    global _parsed
    target = Path(CONFIG_PATH).resolve()
    fd, name = tempfile.mkstemp(dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            yaml.dump(data, output)
        shutil.copymode(target, temporary)
        try:
            os.replace(temporary, target)
        except OSError as exc:
            if exc.errno != errno.EBUSY:
                raise
            # Linux cannot replace a Docker single-file bind mount. Keep its inode
            # and write only after the complete YAML has been serialized.
            payload = temporary.read_bytes()
            with target.open("r+b") as mounted:
                original = mounted.read()
                mounted.seek(0)
                try:
                    mounted.write(payload)
                    mounted.truncate()
                    mounted.flush()
                except OSError:
                    mounted.seek(0)
                    mounted.write(original)
                    mounted.truncate()
                    raise
        _parsed = (None, None)
    finally:
        temporary.unlink(missing_ok=True)

def _set(section, path, value):
    section[path.split('.')[-1]] = value
    # Keep manual source-language changes atomic for UI and CLI callers.
    if path == "whisper.language" and value != "auto":
        section["detected_language"] = value

def load_key(key):
    with lock:
        value = _read_cached()
        for k in key.split('.'):
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                raise KeyError(f"Key '{k}' not found in configuration")
        # Callers may change what they get; the cached file must not follow.
        return copy.deepcopy(value) if isinstance(value, (dict, list)) else value

def load_key_or(key, default):
    """Read an optional key; config.yaml files written before the key existed keep working."""
    try:
        return load_key(key)
    except KeyError:
        return default

def update_key(key, new_value, add_missing=False):
    """Set an existing key; add_missing=True also creates a new leaf (settings added after the user's config.yaml)."""
    with lock:
        data = _read()
        keys = key.split('.')
        current = data
        for k in keys[:-1]:
            if isinstance(current, dict) and k in current:
                current = current[k]
            else:
                return False

        if isinstance(current, dict) and (keys[-1] in current or add_missing):
            _set(current, key, new_value)
            _write(data)
            return True
        else:
            raise KeyError(f"Key '{keys[-1]}' not found in configuration")

def save_settings(values):
    """Write {"section.key": value} together; sections that an older config.yaml does not have are created."""
    with lock:
        data = _read() or {}
        for path, value in values.items():
            section = data
            for name in path.split('.')[:-1]:
                if not isinstance(section.get(name), dict):
                    section[name] = {}
                section = section[name]
            _set(section, path, value)
        _write(data)

# basic utils
def get_source_language():
    whisper = load_key("whisper")
    language = whisper["language"]
    if language == "auto":
        language = whisper.get("detected_language")
    if not isinstance(language, str) or not language or language == "auto":
        raise ValueError("Source language is unknown. Run transcription first or select a language.")
    return language


# Written without spaces between words. Any other language (everything else Qwen3-ASR or
# WhisperX can detect, e.g. ko, vi, pt, ar) joins with a space unless config.yaml says otherwise.
LANGUAGES_WITHOUT_SPACE = {"zh", "yue", "ja", "th", "lo", "km", "my", "bo"}


def get_joiner(language):
    if language in load_key_or('language_split_with_space', []):
        return " "
    elif language in load_key_or('language_split_without_space', []):
        return ""
    if not isinstance(language, str) or not language or language == "auto":
        raise ValueError(f"Unsupported language code: {language!r}")
    return "" if language.lower() in LANGUAGES_WITHOUT_SPACE else " "


# Scripts that are written without spaces; their letters never get a space from join_words.
_UNSPACED_SCRIPTS = ("CJK", "HIRAGANA", "KATAKANA", "HALFWIDTH KATAKANA", "IDEOGRAPHIC", "BOPOMOFO",
                     "THAI", "LAO", "KHMER", "MYANMAR", "TIBETAN")


def _spaced_word_char(char):
    """A letter or digit of a script written with spaces (Latin, Cyrillic, Hangul, digits, ...)."""
    if not char.isalnum():
        return False
    try:
        return not unicodedata.name(char).startswith(_UNSPACED_SCRIPTS)
    except ValueError:
        return True


def get_text_joiner(text):
    """Joiner for text whose language code is unknown (translations): follow its script."""
    letters = [char for char in str(text) if char.isalpha()]
    unspaced = sum(1 for char in letters if not _spaced_word_char(char))
    return "" if unspaced * 2 > len(letters) else " "


def join_words(words, joiner):
    """Join words/tokens with the language joiner, keeping code-switched words apart.

    With the "" joiner (zh/ja/th...), a space is added only between two words of spaced
    scripts: when the left part ends and the right part starts with such a letter/digit
    ("Hello" + "Fiona" -> "Hello Fiona"), or the left ends with ASCII ,.!?;: and the right
    starts with such a letter ("Hello," + "Fiona"). CJK next to CJK and CJK next to Latin stay
    unspaced as before ("有个" + "meeting" + "啊" -> "有个meeting啊"). Consecutive digits
    stay together (Japanese tokenizers split years into single digits). The " " joiner is unchanged.
    """
    words = [str(word) for word in words]
    if joiner:
        return joiner.join(words)
    text = ""
    for word in words:
        if text and word:
            left, right = text[-1], word[0]
            if (not (left.isdecimal() and right.isdecimal())
                    and _spaced_word_char(right)
                    and (_spaced_word_char(left) or (left in ",.!?;:" and right.isalpha()))):
                text += " "
        text += word
    return text

if __name__ == "__main__":
    print(load_key('language_split_with_space'))
