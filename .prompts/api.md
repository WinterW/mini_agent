# API

All HTTP routes are mounted in [mini_agent/main.py](../mini_agent/main.py) under FastAPI. Static UI is at `/`.

## `POST /api/chat` — Server-Sent Events

Personal assistant endpoint used by the bundled web UI. The memory scope is
fixed server-side as `personal/personal/assistant/default`; clients cannot pass
`tenant_id`, `user_id`, `app`, or `namespace`.

### Request body

```json
{
  "messages": [
    { "role": "user", "content": "List the dir." }
  ],
  "provider": null,                // optional override
  "model": null,                   // optional override
  "system_prompt": null,           // optional
  "max_steps": null,               // optional, 1..100
  "session_id": null
}
```

Requests are validated before the SSE stream starts: `messages` must be non-empty, `max_steps` is capped, and extra fields are rejected.

The server treats the **last** `user` message as the new turn; everything before it is replayed history. Assistant turns may include `tool_calls`. `tool` turns must include `tool_call_id` and `name`. For a consistent replay, include every `tool` message that follows an assistant with `tool_calls`; omitting both saves tokens (the web UI can toggle this behavior).

The bundled `web/index.html` keeps full transcripts locally and sends either the full chain or only `user` + plain `assistant` `content` depending on **Include tool context in requests** in Settings.

When `session_id` is present, the server loads history only from the personal-assistant scope and treats the request body as the current user turn.

### Response

`Content-Type: text/event-stream`. Each event has the shape:

```
event: <type>
data: <json>

```

Types and payloads match the [agent loop](agent-loop.md#event-types) table.

Sample stream excerpt:

```
event: step
data: {"index": 0}

event: token
data: {"text": "Sure, "}

event: tool_call
data: {"id": "call_1", "name": "fs_list", "arguments": {"path": "."}}

event: tool_result
data: {"id": "call_1", "name": "fs_list", "result": "[{\"name\":\"README.md\", ...}]"}

event: token
data: {"text": "Here are the files."}

event: done
data: null
```

### Cancellation

If the client closes the connection (`request.is_disconnected()`), the loop stops on the next event boundary. No partial state persists server-side — the client owns the conversation.

### Errors

- `422` JSON — request validation failed before streaming starts.
- Inline `event: error` — runtime errors (provider 5xx, max_steps exceeded). The HTTP response is still 200 because SSE began.

## `POST /api/service/zhaopin/chat` — Server-Sent Events

Optional service endpoint for the zhaopin scenario. It is mounted only when
`SERVICE_MODULES=services.zhaopin.api:router` is configured. Clients provide
only user identity and messages; tenant/app/namespace/session policy is owned
by `ZhaopinServiceOrchestrator`.

```json
{
  "user_id": "user-123",
  "messages": [
    { "role": "user", "content": "Recommend jobs for me." }
  ],
  "new_session": false
}
```

The orchestrator fixes scope as `tenant_id=ok`, `app=zhaopin`,
`namespace=default`. It reuses the latest active session for the user; when
`new_session=true`, previous active sessions are archived and a new one is
created. The stream begins with:

```
event: session
data: {"session_id":"...","tenant_id":"ok","user_id":"user-123","app":"zhaopin","namespace":"default","created":true}
```

## `GET /api/tools`

Returns the registered tools and their schemas. Used by the UI's developer view.

```json
{ "tools": [ { "name": "shell", "description": "...", "parameters": {...} }, ... ] }
```

## Session and Memory Scope

Low-level memory APIs use the same optional scope fields everywhere:

```json
{
  "tenant_id": "default",
  "user_id": "default",
  "app": "assistant",
  "namespace": "default"
}
```

`GET` / `DELETE` routes receive these as query parameters. `POST /api/sessions`, `POST /api/memories`, and `POST /api/memories/search` receive them in the JSON body. Session and memory reads never cross scope boundaries. These routes are intended for internal/admin/debug usage; public service APIs should hide scope in their orchestrator.

## `GET /api/skills`

Returns the discovered skills:

```json
{ "skills": [ { "name": "...", "description": "...", "source": "local:/...", "trusted": true, "allowed_tools": null }, ... ] }
```

## `POST /api/skills/refresh`

Re-scans all configured skill sources and replaces the in-memory registry.

```json
{ "count": 17 }
```

## `GET /healthz`

Liveness probe. Does NOT call the LLM.

```json
{ "status": "ok", "provider": "openai", "model": "gpt-4o-mini" }
```

## SSE & reverse proxies

When fronted by nginx / traefik, ensure response **buffering and compression are off** for `/api/chat`:

- nginx: `proxy_buffering off; proxy_read_timeout 3600s;`
- traefik: confirm no gzip middleware on this route.

See [deployment.md](deployment.md) for the full guide.
