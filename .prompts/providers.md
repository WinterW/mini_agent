# Providers

## The protocol

```python
class LLMProvider(Protocol):
    async def stream(
        self,
        messages: list[Message],
        tools: list[dict],   # OpenAI function-call schema
    ) -> AsyncIterator[Event]: ...
```

Every adapter:

- Translates internal `Message` to vendor-specific format on the way in.
- Translates vendor stream events to internal `Event` (`token`, `tool_call`, `done`, `error`) on the way out.
- Is the **only** place importing vendor SDKs.

## Built-in adapters

### `OpenAICompatProvider` ([mini_agent/providers/openai_compat.py](../mini_agent/providers/openai_compat.py))

One adapter, five backends. Switch via env:

| Backend  | `LLM_BASE_URL`                                    | Notes                          |
|----------|---------------------------------------------------|--------------------------------|
| OpenAI   | (empty)                                           | Uses default endpoint.         |
| Ollama   | `http://localhost:11434/v1`                       | Local, no API key required.    |
| DeepSeek | `https://api.deepseek.com/v1`                     | Set `LLM_API_KEY`.             |
| Qwen     | `https://dashscope.aliyuncs.com/compatible-mode/v1` | Use OpenAI-compatible mode.    |
| vLLM     | `http://your-vllm:8000/v1`                        | Self-hosted.                   |

Tool calls stream as `delta.tool_calls`; we accumulate by `index`, then emit one `Event("tool_call", ToolCall(...))` per call after the model finishes.

### `AnthropicProvider` ([mini_agent/providers/anthropic_p.py](../mini_agent/providers/anthropic_p.py))

Translates:

- OpenAI function tools → Anthropic `{name, description, input_schema}`.
- Internal `Message` → Anthropic content blocks (with `tool_use` / `tool_result`).
- Streamed `content_block_delta` (`text_delta`, `input_json_delta`) → unified `Event`s.

System messages are concatenated and passed in the `system` parameter (Anthropic separates them from the message list).

## Adding a new provider (4 steps)

1. Create `mini_agent/providers/<vendor>.py` and import its SDK there (only there).
2. Implement an async `stream(messages, tools) -> AsyncIterator[Event]`.
3. Add a branch in `get_provider()` in [mini_agent/providers/base.py](../mini_agent/providers/base.py).
4. Document the toggle and any new env vars in [README.md](../README.md), this file, and [.prompts/changelog.md](changelog.md).

## Error handling

Surface transport errors as `Event("error", "...")` rather than raising. The agent loop will short-circuit and emit a final `error` event to the client. Raising is reserved for misconfiguration discovered before the stream starts.
