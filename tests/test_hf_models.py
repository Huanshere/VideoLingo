"""Speech models: complete cache first, then the source that answers."""
import json

import pytest

import core.utils.hf_models as models


def _snapshot(folder, *names):
    folder.mkdir()
    for name in names:
        (folder / name).write_bytes(b"x")
    return folder


def test_incomplete_downloads_are_recognized(tmp_path):
    assert not models._has_weights(_snapshot(tmp_path / "config", "config.json"))
    assert not models._has_weights(_snapshot(tmp_path / "weights", "model.bin"))
    whisper = _snapshot(tmp_path / "whisper", "config.json", "model.bin")
    assert models._has_weights(whisper)
    assert not models._has_files(whisper, ("config.json", "model.bin", "tokenizer.json"))
    (whisper / "tokenizer.json").write_bytes(b"x")
    assert models._has_files(whisper, ("config.json", "model.bin", "tokenizer.json"))
    sharded = _snapshot(tmp_path / "sharded", "config.json", "model-1.safetensors")
    (sharded / "model.safetensors.index.json").write_text(
        json.dumps({"weight_map": {"a": "model-1.safetensors", "b": "model-2.safetensors"}}))
    assert not models._has_weights(sharded)
    (sharded / "model-2.safetensors").write_bytes(b"x")
    assert models._has_weights(sharded)
    (sharded / 'model-2.safetensors').write_bytes(b'')
    assert not models._has_weights(sharded)
    for content in ('{}', '{', '{"weight_map":{}}'):
        (sharded / 'model.safetensors.index.json').write_text(content)
        assert not models._has_weights(sharded)


@pytest.mark.parametrize("official,mirror,first", [
    (0.3, 0.1, models.OFFICIAL),  # fast enough: no reason to leave the official source
    (3.0, 0.1, models.MIRROR),
    (3.0, 5.0, models.OFFICIAL),
    (float("inf"), 0.1, models.MIRROR),
    (float("inf"), float("inf"), models.MIRROR),
])
def test_the_faster_source_comes_first(monkeypatch, official, mirror, first):
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setattr(models, "measure_latency", lambda url: official if url.startswith(models.OFFICIAL) else mirror)
    order = models.endpoints("Qwen/demo")
    assert order[0] == first and set(order) == {models.OFFICIAL, models.MIRROR}


def test_a_configured_endpoint_is_the_only_one(monkeypatch):
    monkeypatch.setenv("HF_ENDPOINT", "https://own.example/")
    monkeypatch.setattr(models, "measure_latency", lambda url: pytest.fail("must not test"))
    assert models.endpoints("Qwen/demo") == ["https://own.example"]


def test_a_cached_model_needs_no_network(monkeypatch):
    monkeypatch.setattr(models, "cached_model", lambda repo, required=(): "cached")
    monkeypatch.setattr(models, "endpoints", lambda repo: pytest.fail("must not use the network"))
    assert models.fetch_model("Qwen/demo") == "cached"


@pytest.mark.parametrize("working,tried", [("b", ["a", "b"]), (None, ["a", "b"])])
def test_the_next_source_is_tried_after_a_failure(monkeypatch, working, tried):
    used = []
    monkeypatch.setattr(models, "endpoints", lambda repo: ["a", "b"])
    monkeypatch.setattr(models, "_download", lambda repo, endpoint: used.append(endpoint) or endpoint == working)
    monkeypatch.setattr(models, "cached_model", lambda repo, required=(): "folder" if working in used else None)
    if working:
        assert models.fetch_model("Qwen/demo") == "folder"
    else:
        with pytest.raises(RuntimeError, match="HF_ENDPOINT"):
            models.fetch_model("Qwen/demo")
    assert used == tried


def test_stopping_the_task_ends_the_download(monkeypatch):
    class Process:
        code = None
        def poll(self): return self.code
        def kill(self): self.code = -9
        def wait(self): pass

    process, seen = Process(), {}

    def stop():
        raise KeyboardInterrupt

    monkeypatch.setattr(models.subprocess, "Popen", lambda command, env: seen.update(env) or process)
    monkeypatch.setattr(models, "check_cancel", stop)
    with pytest.raises(KeyboardInterrupt):
        models._download("Qwen/demo", models.MIRROR)
    assert process.code == -9
    assert (seen["HF_ENDPOINT"], seen["HF_HUB_DISABLE_XET"], seen["HF_HUB_ENABLE_HF_TRANSFER"]) == (models.MIRROR, "1", "0")
