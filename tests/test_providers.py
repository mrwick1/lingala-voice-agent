"""Provider settings."""

from agent import providers


def test_llm_disables_parallel_tool_calls(monkeypatch):
    # Two tool calls in one reply would run two transitions; the last one wins.
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    assert providers.make_llm()._settings.extra["parallel_tool_calls"] is False


def test_empty_llm_key_falls_back_to_openai_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai")
    monkeypatch.setenv("LLM_API_KEY", "")
    assert providers.make_llm()._client.api_key == "openai"
