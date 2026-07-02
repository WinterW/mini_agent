# Mini Agent

> A minimal but complete general-purpose LLM agent: Python + FastAPI + a single-file Web UI.
> Multi-provider, tool-using, streaming, and ready to consume the SKILL.md ecosystem.

> Contributors and coding agents — read [AGENT.md](AGENT.md) and [.prompts/conventions.md](.prompts/conventions.md) before making changes.

## Features

- **Multi-provider, low coupling.** OpenAI, Anthropic, OpenAI-compatible (DeepSeek / Qwen / vLLM), and local Ollama — all behind a single 1-method `LLMProvider` protocol.
- **Tool calling.** `shell`, `fs_read` / `fs_write` / `fs_list`, `str_replace` / `insert_lines` / `create_file`, `grep` / `find_files`, `http_fetch` ship built-in. Filesystem tools are constrained by `TOOL_WORKSPACE_ROOTS`; `TOOL_MODE` / allow-deny lists control what the model can see. Edit tools auto-verify code with lint.
- **Streaming end-to-end.** SSE from the model all the way to the browser, including token deltas, tool calls, and tool results.
- **SKILL.md ecosystem.** Drop in any directory of `SKILL.md` files (Claude Code / Cursor / Codex compatible). Skills are listed in the system prompt and loaded on demand by the model. Trust domains and `allowed-tools` provide a sane safety floor.
- **Session & Memory.** Optional tiered memory system: session persistence (InMemory/File/SQLite/Redis), long-term facts retrieval, context compaction. File/SQLite are suitable for personal assistants and local service tests; Redis v2 is the early online-service backend, with split backends reserved for later mixed storage.
- **Orchestration layer.** `AgentRunner` + per-scenario `Orchestrator` pattern. Personal assistant owns memory scope server-side; company-specific services can be mounted as optional modules — no core changes.
- **One-file UI.** `web/index.html` — no build, no framework, with personal assistant mode plus optional service mode.
- **Docker-first deployment.** Multi-stage `python:3.12-slim` image, `docker compose up -d --build`, optional `--profile ollama` for a self-contained stack.

## Quick start

### 1) Local

```bash
git clone <this repo> mini_agent && cd mini_agent
uv sync
cp .env.example .env
# edit .env — set LLM_API_KEY (or use Ollama, see below)
uv run uvicorn mini_agent.main:app --reload
# open http://localhost:8000
```

### 2) Docker (recommended)

```bash
cp .env.example .env
docker compose up -d --build
# open http://localhost:8000
```

### 3) Docker + local Ollama (no API keys needed)

```bash
docker compose --profile ollama up -d --build
docker exec mini-agent-ollama ollama pull qwen2.5
# in .env:
#   LLM_BASE_URL=http://ollama:11434/v1
#   LLM_MODEL=qwen2.5
docker compose restart app
```

## Switching providers

Edit `.env` — no code changes:

```bash
# OpenAI
LLM_PROVIDER=openai
LLM_MODEL=gpt-4o-mini
LLM_API_KEY=sk-...

# Anthropic / Claude
LLM_PROVIDER=anthropic
LLM_MODEL=claude-3-5-sonnet-latest
ANTHROPIC_API_KEY=sk-ant-...

# DeepSeek (OpenAI-compatible)
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
LLM_API_KEY=sk-...

# Local Ollama
LLM_PROVIDER=openai
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=qwen2.5

# Self-hosted vLLM
LLM_PROVIDER=openai
LLM_BASE_URL=http://your-vllm:8000/v1
LLM_MODEL=Qwen/Qwen2.5-7B-Instruct
LLM_API_KEY=EMPTY
```

## Adding a tool (3 lines)

Create `mini_agent/tools/my_tool.py`:

```python
from .registry import tool

@tool
def my_tool(target: str, count: int = 1) -> str:
    """One-line description shown to the model."""
    return f"did {count}x: {target}"
```

Then add `from . import my_tool` to [mini_agent/tools/\_\_init\_\_.py](mini_agent/tools/__init__.py). Restart. Done — the model sees it on the next chat call.

Full guide: [.prompts/tools.md](.prompts/tools.md).

## Adding skills (existing SKILL.md library)

Point `SKILLS_PATHS` at any directory containing `SKILL.md` files. The default `.env.example` already includes `~/.claude/skills`, `~/.cursor/skills-cursor`, and `~/.codex/skills` — anything you have installed for those tools is picked up automatically.

```bash
SKILLS_PATHS=./skills:~/.claude/skills:~/some/private/skills
SKILLS_TRUSTED_PATHS=./skills:~/.claude/skills    # only trusted ones may run scripts
```

Authoring your own skill is one Markdown file with frontmatter — see [.prompts/skills.md](.prompts/skills.md).

## Project layout

```
mini_agent/
  agent/          # core loop, message/event model, prompts (no LLM SDK imports)
  providers/      # OpenAICompat + Anthropic adapters (the only place SDKs are imported)
  tools/          # @tool registry + built-in tools
  skills/         # SKILL.md discovery, registry, and tool surface
  memory/         # session management, long-term memory, context compaction (independent package)
  summarizer.py   # LLM provider adapter for memory's provider-neutral summary protocol
  api/            # FastAPI routes (SSE chat, sessions/memories, health, skills, tools)
  runner.py       # AgentRunner building block (stateless)
  orchestrator.py # DefaultOrchestrator building block (combines Runner + Memory)
  orchestrators/  # built-in scenario orchestrators
  main.py         # FastAPI app with lifespan + static UI mount
services/         # optional company/service extensions, loaded by SERVICE_MODULES
web/index.html    # single-file Web UI
tests/            # pytest + pytest-asyncio
.prompts/         # topical docs (architecture, providers, tools, skills, memory, ...)
AGENT.md          # progressive-disclosure entry for coding agents
```

Detailed map: [.prompts/architecture.md](.prompts/architecture.md).

## Development

```bash
uv sync
uv run pytest
uv run ruff check app tests services
uv run uvicorn mini_agent.main:app --reload
```

Redis memory backend is optional:

```bash
uv sync --extra redis
MEMORY_BACKEND=redis
MEMORY_REDIS_URL=redis://localhost:6379/0
MEMORY_REDIS_SESSION_TTL_SECONDS=2592000
MEMORY_REDIS_SESSION_MESSAGE_CHUNK_SIZE=256
MEMORY_SESSION_FULL_READ_MAX_MESSAGES=2000
```

Redis session messages are stored in chunked lists to avoid single-key large
values. Redis-only keeps complete active-session history, so total Redis memory
can still grow; use PostgreSQL as the eventual session fact source when strict
long-term retention and memory control are required.

For Redis Cluster, use cluster mode and the v2 hash-tagged key schema:

```bash
MEMORY_BACKEND=redis
MEMORY_REDIS_URL=redis+cluster://redis-cluster:6379
MEMORY_REDIS_CLUSTER=true
```

PostgreSQL memory backend is optional:

```bash
uv sync --extra postgres
MEMORY_LONGTERM_BACKEND=postgres
MEMORY_POSTGRES_DSN=postgresql://user:pass@localhost:5432/mini_agent
```

Service deployments can compose independent backends without Redis/Postgres session dual-write:

```bash
MEMORY_SESSION_BACKEND=redis
MEMORY_LONGTERM_BACKEND=postgres
```

CI-like sanity:

```bash
docker build -t mini-agent:test .
docker run --rm -p 8765:8000 --env-file .env mini-agent:test &
curl -fsS http://localhost:8765/healthz
```

## API surface

| Route                       | Method | Purpose                                     |
|-----------------------------|--------|---------------------------------------------|
| `/`                         | GET    | Web UI                                      |
| `/api/chat`                 | POST   | Personal assistant SSE stream               |
| `/api/sessions`             | GET    | List sessions                               |
| `/api/sessions`             | POST   | Create session                              |
| `/api/sessions/{id}`        | GET    | Get session details                         |
| `/api/sessions/{id}`        | DELETE | Delete session                              |
| `/api/sessions/{id}/compress` | POST | Run configured session compactor            |
| `/api/memories`             | GET    | List memories                               |
| `/api/memories`             | POST   | Add a memory                                |
| `/api/memories/search`      | POST   | Search memories                             |
| `/api/memories/{id}`        | DELETE | Delete a memory                             |
| `/api/tools`                | GET    | List registered tools                       |
| `/api/skills`               | GET    | List discovered skills                      |
| `/api/skills/refresh`       | POST   | Re-scan all skill sources                   |
| `/healthz`                  | GET    | Liveness probe                              |

Full contract: [.prompts/api.md](.prompts/api.md).

Memory-backed session and memory routes are scoped by `tenant_id`, `user_id`, `app`, and `namespace`. Public scenario APIs do not expose those scope fields; each orchestrator fixes them server-side.

Optional service routers are loaded from `SERVICE_MODULES` in `module:attribute` format. For example, `SERVICE_MODULES=services.zhaopin.api:router` mounts `/api/service/zhaopin/chat` without importing that company-specific service from `mini_agent/main.py` or `mini_agent/state.py`.

## Tool safety configuration

By default, filesystem/edit/search tools can only access the current project root:

```bash
TOOL_WORKSPACE_ROOTS=.
TOOL_MODE=all
TOOL_ALLOWLIST=
TOOL_DENYLIST=
SHELL_WORKING_DIR=.
HTTP_FETCH_ALLOWED_HOSTS=
HTTP_FETCH_ALLOW_PRIVATE_IPS=false
```

Use `TOOL_MODE=none` for a no-tool agent. Use `TOOL_MODE=allowlist` with `TOOL_ALLOWLIST=fs_read,fs_list,grep` to expose only named tools. For production, prefer denylisting write/shell/script tools, mounting only explicit working directories, and using `HTTP_FETCH_ALLOWED_HOSTS` when the agent should fetch from known domains only.

When `MEMORY_CONTEXT_STRATEGY=summary`, summary generation can use a dedicated model and prompt:

```bash
MEMORY_SUMMARY_PROVIDER=
MEMORY_SUMMARY_MODEL=
MEMORY_SUMMARY_SYSTEM_PROMPT=
MEMORY_SUMMARY_PROMPT_FILE=
```

Empty provider/model values reuse the main agent `LLM_PROVIDER` / `LLM_MODEL`; a prompt file takes precedence over the inline prompt.

## Documentation

For users: this README is the front door.
For coding agents and contributors: [AGENT.md](AGENT.md) is the progressive-disclosure entry. From there:

- [.prompts/architecture.md](.prompts/architecture.md)
- [.prompts/agent-loop.md](.prompts/agent-loop.md)
- [.prompts/providers.md](.prompts/providers.md)
- [.prompts/tools.md](.prompts/tools.md)
- [.prompts/skills.md](.prompts/skills.md)
- [.prompts/memory.md](.prompts/memory.md) — session & memory system
- [.prompts/orchestrator.md](.prompts/orchestrator.md) — orchestration layer
- [.prompts/deployment.md](.prompts/deployment.md)
- [.prompts/api.md](.prompts/api.md)
- [.prompts/frontend.md](.prompts/frontend.md)
- [.prompts/conventions.md](.prompts/conventions.md) — sync checklist for any change
- [.prompts/decisions.md](.prompts/decisions.md) — ADRs
- [.prompts/changelog.md](.prompts/changelog.md)

## Modification sync protocol

Whenever you change code or config, run the **sync checklist**: update `AGENT.md` (if a new boundary/command/protocol), the matching `.prompts/*.md` topic, this README (if user-visible behavior changed), append a one-line entry to [.prompts/changelog.md](.prompts/changelog.md), and add an ADR for non-trivial decisions.

Full checklist: [.prompts/conventions.md](.prompts/conventions.md).

## License

MIT.
