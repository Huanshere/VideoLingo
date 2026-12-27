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
    monkeypatch.setattr(models, "cached_model", lambda repo, required, revision: "cached")
    monkeypatch.setattr(models, "endpoints", lambda repo: pytest.fail("must not use the network"))
    assert models.fetch_model("Qwen/demo") == "cached"


@pytest.mark.parametrize("working,tried", [("b", ["a", "b"]), (None, ["a", "b"])])
def test_the_next_source_is_tried_after_a_failure(monkeypatch, working, tried):
    used = []
    monkeypatch.setattr(models, "endpoints", lambda repo: ["a", "b"])
    monkeypatch.setattr(models, "_download", lambda repo, endpoint, revision: used.append(endpoint) or endpoint == working)
    monkeypatch.setattr(models, "cached_model", lambda repo, required, revision: "folder" if working in used else None)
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


def test_a_pinned_commit_is_looked_up_and_downloaded(monkeypatch):
    commit, seen = "b" * 40, []
    monkeypatch.setattr(models, "endpoints", lambda repo: [models.OFFICIAL])
    monkeypatch.setattr(models, "cached_model", lambda repo, required, revision: seen.append(revision) or (
        "folder" if len(seen) > 1 else None))
    process = type("Process", (), {"poll": lambda self: 0, "returncode": 0})()
    monkeypatch.setattr(models.subprocess, "Popen", lambda command, env: seen.append(command[-1]) or process)
    assert models.fetch_model("owner/demo", revision=commit) == "folder"
    assert seen == [commit] * 3


@pytest.mark.parametrize("source", ["environment", "saved_login"])
@pytest.mark.parametrize("official", [False, True])
def test_only_official_hub_receives_credentials(tmp_path, monkeypatch, source, official):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("HF_TOKEN_PATH", str(tmp_path / "token"))
    monkeypatch.setenv("HF_HUB_DISABLE_IMPLICIT_TOKEN", "0")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    if source == "environment":
        monkeypatch.setenv("HF_TOKEN", "hf_test_only")
    else:
        (tmp_path / "token").write_text("hf_test_only", encoding="utf-8")

    requests = []
    revision = "a" * 40

    class Mirror(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.path, "Authorization" in self.headers))
            if "/tree/" in self.path:
                body = json.dumps([{"type": "file", "path": "config.json", "size": 2, "oid": revision}]).encode()
            elif self.path.startswith("/api/agent-harnesses"):
                body = b"{}"
            elif self.path.startswith("/api/"):
                body = json.dumps({"id": "Qwen/demo", "sha": revision,
                                   "siblings": [{"rfilename": "config.json"}]}).encode()
            else:
                body = b"{}"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Repo-Commit", revision)
            self.send_header("ETag", '"demo"')
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_HEAD = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Mirror) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            endpoint = f"http://127.0.0.1:{server.server_port}"
            if official:
                monkeypatch.setattr(models, "OFFICIAL", endpoint)
            assert models._download("Qwen/demo", endpoint)
        finally:
            server.shutdown()
            thread.join()
    assert any(path.startswith("/api/") for path, _ in requests)
    assert any(path.endswith("/config.json") for path, _ in requests)
    assert any(authenticated for _, authenticated in requests) == official


def test_cached_model_without_repository_metadata(tmp_path, monkeypatch):
    from huggingface_hub import constants

    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    repo = tmp_path / "models--Qwen--demo"
    revision = "a" * 40
    for directory in ("refs", "trees", "snapshots"):
        (repo / directory).mkdir(parents=True)
    (repo / "refs/main").write_text(revision)
    names = ["config.json", "model.safetensors", ".gitattributes", "README.md", "onnx/model.onnx", "pytorch_model.bin"]
    tree = {"format_version": 1, "files": {name: {"size": 1, "blob_id": "b" * 40} for name in names}}
    (repo / "trees" / f"{revision}.json").write_text(json.dumps(tree))
    folder = _snapshot(repo / "snapshots" / revision, "config.json", "model.safetensors")
    assert models.cached_model("Qwen/demo") == str(folder)
    (folder / "model.safetensors").unlink()
    assert models.cached_model("Qwen/demo") is None
