# Frontend

The entire UI is one file: [web/index.html](../web/index.html). No build step, no framework. ~330 lines of HTML + CSS + vanilla JS.

## Layout

```
+---------------------------------------------+
| header  [Mini Agent] [status] [stop/settings] |
+---------------------------------------------+
| thread (scrolling)        | drawer         |
|  - user / assistant / tool|  - provider    |
|    bubbles                |  - model       |
|  - skill_loaded callouts  |  - skills list |
|  - error blocks           |                |
+---------------------------------------------+
| composer  [textarea] [send]                |
+---------------------------------------------+
```

## State

```js
let history = [];          // [{role, content, tool_calls?}]
let abortController = null;
let allSkills = [];        // populated from /api/skills
let currentSessionId = ''; // optional server-side session
```

`history` is sent verbatim with each request. The server treats the last `user` as the new turn. Assistant entries are appended once a turn finishes (on `done`).

## SSE consumption

The browser's native `EventSource` only supports GET, so we use `fetch()` + `ReadableStream`:

```js
const resp = await fetch('/api/chat', { method: 'POST', body: ... });
const reader = resp.body.getReader();
const decoder = new TextDecoder();
let buf = '';
while (true) {
  const { value, done } = await reader.read();
  if (done) break;
  buf += decoder.decode(value, { stream: true });
  const events = buf.split(/\n\n/);
  buf = events.pop();
  for (const block of events) {
    // parse "event: X\ndata: {...}"
  }
}
```

## Event → DOM mapping

| Event                    | UI                                                     |
|--------------------------|--------------------------------------------------------|
| `step`                   | divider line "— step N —"                              |
| `token`                  | append to current assistant bubble                     |
| `tool_call`              | open a `<details>` "tool_call: name" with args + result placeholder |
| `tool_result`            | fill the matching `<details>` result block             |
| `skill_loaded`           | green-bar callout with name + allowed_tools pill       |
| `skill_script_executed`  | (silent — already shown as a tool_result)              |
| `done`                   | flush assistant turn into `history`                    |
| `error`                  | red bubble                                             |

## Settings drawer

Drives the optional fields of the `POST /api/chat` body:

| Drawer field        | Request key      |
|---------------------|------------------|
| Provider            | `provider`       |
| Model override      | `model`          |
| Max steps           | `max_steps`      |
| System prompt       | `system_prompt`  |
| Session selector    | `session_id`     |

Empty values are sent as `null` so the server falls back to env defaults.

## Skills panel

`GET /api/skills` populates `allSkills`. The filter input does in-place client-side substring search. The Refresh button POSTs to `/api/skills/refresh`. Trusted skills get a star.

Skill names and descriptions are rendered with DOM text nodes, never user-controlled `innerHTML`. The Stop button aborts the in-flight fetch stream. The Sessions panel uses `/api/sessions` when memory is enabled and falls back to stateless mode when memory returns 503.

## Why no framework?

- Goal is "minimal but complete". A 300-line file beats a build pipeline.
- The interaction is fundamentally a single chat thread + SSE stream. React or Vue would add many KB and zero capability.
- It's trivial for a coding agent (LLM) to read and modify in one pass.
