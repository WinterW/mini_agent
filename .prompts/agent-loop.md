# Agent loop

The loop lives entirely in [mini_agent/agent/core.py](../mini_agent/agent/core.py) and emits a stream of `Event`s defined in [mini_agent/agent/messages.py](../mini_agent/agent/messages.py).

## State machine

```mermaid
stateDiagram-v2
    [*] --> NewStep
    NewStep --> Streaming: provider.stream()
    Streaming --> Streaming: token / tool_call deltas
    Streaming --> NoTools: stream ends w/o tool_calls
    Streaming --> InvokeTools: stream ends w/ tool_calls
    NoTools --> Done: emit done
    InvokeTools --> NewStep: append tool messages
    NewStep --> MaxStepsReached: step >= max_steps
    MaxStepsReached --> Error: emit error
    Done --> [*]
    Error --> [*]
```

## Event types

| Type                     | Payload                                            |
|--------------------------|----------------------------------------------------|
| `session`                | session metadata emitted by scenario orchestrators |
| `step`                   | `{"index": int}`                                   |
| `token`                  | `{"text": str}`                                    |
| `tool_call`              | `{"id", "name", "arguments"}`                      |
| `tool_result`            | `{"id", "name", "result"}`                         |
| `skill_loaded`           | summary of the loaded skill (audit)                |
| `skill_script_executed`  | `{"args", "result_len"}` (audit)                   |
| `done`                   | `null`                                             |
| `error`                  | string message                                     |

The Agent never produces an event without a matching `data` payload (or `null` for `done`).

## Controls

- `max_steps` — hard cap on iterations. Default 10.
- `tool_timeout` — per-tool wall clock cap, in seconds. Default 60.
- The chat handler aborts mid-stream when `Request.is_disconnected()` is true.

## Allowed-tools intersection

When `load_skill(name)` succeeds and the loaded record has `allowed_tools` declared in its frontmatter, the Agent shrinks the tool schema list to that intersection on the **next** turn. This is what enforces the "skill says fs_read only" boundary at the model level.

## Error recovery

- Tool failures become `ToolError` exceptions caught by the Agent; the message goes back to the model as a `tool` message prefixed with `ERROR:`. The model often self-corrects.
- Provider transport errors emit a final `Event("error", ...)`; the loop stops, the SSE stream emits the same event, and the client gives up.
- `max_steps` exhaustion emits `Event("error", "max_steps exceeded")`.

## Where to extend

- **Memory / RAG**: prepend a retrieval message to `self.messages` before `provider.stream()`.
- **Multi-agent / sub-tasks**: wrap a child `Agent.run()` as a `@tool` named `spawn_agent`.
- **Approval gating**: add a `pre_tool_hook(call) -> bool` and yield a `tool_request_pending` event for the UI to confirm.
