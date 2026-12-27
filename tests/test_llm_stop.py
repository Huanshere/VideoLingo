"""Use the real SDK with an offline HTTP transport."""
import importlib

import httpx
import openai
import pytest

from core.task_runner import StopTask, TaskRunner


@pytest.mark.parametrize("status", [429, 503])
def test_stop_during_http_error_prevents_sdk_and_outer_retries(monkeypatch, status):
    llm = importlib.import_module("core.utils.ask_gpt")
    runner = TaskRunner()
    runner.state = "running"
    runner._pause_event.set()
    monkeypatch.setattr(TaskRunner, "_current", runner)
    states = []

    def respond(request):
        states.append(runner.state)
        runner.stop()
        return httpx.Response(status, json={"error": {"message": "offline"}})

    config = {"api.key": "offline", "api.base_url": "https://example.invalid/v1", "api.model": "test"}
    monkeypatch.setattr(llm, "load_key", config.get)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(llm, "OpenAI", lambda **kw: openai.OpenAI(http_client=client, **kw))
        llm._client.cache_clear()
        try:
            with pytest.raises(StopTask):
                llm.ask_gpt("test", use_cache=False)
        finally:
            llm._client.cache_clear()
    assert states == ["running"]
