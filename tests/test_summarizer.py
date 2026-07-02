"""Tests for the LLM-to-memory summarizer adapter."""

from __future__ import annotations

from mini_agent.agent.messages import Event, Message
from mini_agent.summarizer import LLMSummarizer


async def test_llm_summarizer_uses_message_objects_and_full_delta_for_provider():
    class Provider:
        async def stream(self, messages, tools):
            assert all(isinstance(message, Message) for message in messages)
            assert "Update the rolling session summary" in messages[0].content
            assert "old summary" in messages[1].content
            assert "message 0" in messages[1].content
            assert "message 9" in messages[1].content
            yield Event("token", {"text": "short summary"})
            yield Event("done", None)

    summarizer = LLMSummarizer(Provider())
    messages = [
        {"role": "user", "content": f"message {index} " + "x" * 200}
        for index in range(10)
    ]

    summary = await summarizer.summarize("old summary", messages)

    assert summary == "short summary"


async def test_llm_summarizer_accepts_custom_system_prompt():
    class Provider:
        async def stream(self, messages, tools):
            assert messages[0].content == "custom summary prompt"
            yield Event("token", {"text": "custom summary"})
            yield Event("done", None)

    summarizer = LLMSummarizer(Provider(), system_prompt="custom summary prompt")

    summary = await summarizer.summarize("old", [{"role": "user", "content": "new"}])

    assert summary == "custom summary"


async def test_llm_summarizer_returns_existing_summary_for_empty_delta():
    class Provider:
        async def stream(self, messages, tools):
            raise AssertionError("provider should not be called")
            yield

    summary = await LLMSummarizer(Provider()).summarize("existing", [])

    assert summary == "existing"
