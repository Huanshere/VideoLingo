import importlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

llm = importlib.import_module("core.utils.ask_gpt")


@pytest.fixture
def log(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "_answers", {})
    monkeypatch.setattr(llm, "GPT_LOG_FOLDER", str(tmp_path))
    return tmp_path / "default.json"


def save(prompt):
    llm._save_cache("local", str(prompt), "text", "json", {"id": prompt})


@pytest.mark.parametrize("tail", [b"", b",", b', {"prompt": "abc', b', {"prompt": "\xe4\xb8'])
def test_partial_append_keeps_complete_answers_and_original(log, tail):
    save(0)
    damaged = log.read_bytes().rstrip(b"]") + tail
    log.write_bytes(damaged)
    llm._answers.clear()  # a restart: on Windows the size and time of the file can still be the same
    assert llm._load_cache("0", "json", "default") == {"id": 0}
    save(1)
    assert len(json.loads(log.read_text())) == 2
    assert next(log.parent.glob("*.bak")).read_bytes() == damaged


def test_invalid_middle_stays_untouched(log):
    broken = b'[{"bad":, {"valid":1}]'
    log.write_bytes(broken)
    with pytest.raises(ValueError):
        save(0)
    assert log.read_bytes() == broken


def test_parallel_records_remain_readable_after_eviction(log, monkeypatch):
    monkeypatch.setattr(llm, "MAX_LOGS", 2)
    monkeypatch.setattr(llm, "MAX_ANSWERS", 3)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(save, range(80)))
    for title in "abc":
        llm._load_cache("x", "json", title)
    assert len(llm._answers) == 2
    assert len(json.loads(log.read_text())) == 80
    for i in range(80):
        assert llm._load_cache(str(i), "json", "default") == {"id": i}
