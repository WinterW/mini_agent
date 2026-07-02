# Mini Agent

A minimal but complete general-purpose LLM agent: Python + FastAPI + a single-file Web UI. Supports OpenAI, Anthropic, OpenAI-compatible endpoints (DeepSeek / Qwen / vLLM) and Ollama, with tool calling, SSE streaming, and consumption of the SKILL.md ecosystem.

## TL;DR
- Entry: [mini_agent/main.py](mini_agent/main.py) (FastAPI). UI: [web/index.html](web/index.html).
- Core loop: [mini_agent/agent/core.py](mini_agent/agent/core.py), provider-agnostic.
- Run: `uv run uvicorn mini_agent.main:app --reload` then open http://localhost:8000

## Module boundaries (one-line rules)
- [mini_agent/agent/](mini_agent/agent/) only depends on [mini_agent/agent/messages.py](mini_agent/agent/messages.py); **must not import** any LLM SDK.
- [mini_agent/providers/](mini_agent/providers/) is the **only** place allowed to import `openai` / `anthropic`.
- [mini_agent/tools/](mini_agent/tools/) functions must be decorated with `@tool` and use JSON-serializable arg types.
- Built-in file/edit/search tools must resolve paths through the shared tool policy (`TOOL_WORKSPACE_ROOTS`); shell/http_fetch safety switches live in config.
- [mini_agent/skills/](mini_agent/skills/) handles SKILL.md discovery and exposes `list_skills` / `load_skill` / `run_skill_script` as regular tools.
- [mini_agent/memory/](mini_agent/memory/) is a standalone package — **must not import** from agent/tools/providers.
- [mini_agent/summarizer.py](mini_agent/summarizer.py) adapts the provider message/event contract to memory's provider-neutral `Summarizer` protocol.
- Memory records are scoped by `tenant_id/user_id/app/namespace`; scenario orchestrators must fix trusted scope server-side for public APIs.
- [mini_agent/runner.py](mini_agent/runner.py) is a stateless building block — creates and streams an Agent.
- [mini_agent/orchestrator.py](mini_agent/orchestrator.py) is the generic Runner + Memory building block.
- [mini_agent/orchestrators/](mini_agent/orchestrators/) contains built-in scenario orchestrators such as personal assistant.
- [services/](services/) contains optional company/service extensions loaded by `SERVICE_MODULES`; keep non-generic business services out of `mini_agent/main.py` and `mini_agent/state.py`.
- [mini_agent/api/](mini_agent/api/) does HTTP/SSE encoding only — no business logic.

## Common commands
- Install: `uv sync` (or `uv pip install -e ".[dev]"`)
- Test: `uv run pytest`
- Serve (dev): `uv run uvicorn mini_agent.main:app --reload`
- Docker: `docker compose up -d --build`
- Docker + local Ollama: `docker compose --profile ollama up -d --build`
- Tail logs: `docker compose logs -f app`

## Tool safety env
- `TOOL_WORKSPACE_ROOTS=.` limits fs/edit/search roots.
- `TOOL_MODE=all|none|allowlist`, `TOOL_ALLOWLIST=`, and `TOOL_DENYLIST=` control tool exposure.
- `SHELL_WORKING_DIR=.` controls shell cwd when `shell` is exposed.
- `HTTP_FETCH_ALLOWED_HOSTS=` and `HTTP_FETCH_ALLOW_PRIVATE_IPS=false` constrain outbound fetches.

## Documentation index (read on demand)
- Architecture & data flow → [.prompts/architecture.md](.prompts/architecture.md)
- Agent loop & events → [.prompts/agent-loop.md](.prompts/agent-loop.md)
- Provider abstraction & adding a new provider → [.prompts/providers.md](.prompts/providers.md)
- Tool protocol & adding a new tool → [.prompts/tools.md](.prompts/tools.md)
- Skills ecosystem (SKILL.md protocol, sources, triggers, security) → [.prompts/skills.md](.prompts/skills.md)
- Memory system (sessions, long-term memory, compression) → [.prompts/memory.md](.prompts/memory.md)
- Orchestration layer (AgentRunner, DefaultOrchestrator, extending) → [.prompts/orchestrator.md](.prompts/orchestrator.md)
- Deployment (Docker / Compose / reverse proxy) → [.prompts/deployment.md](.prompts/deployment.md)
- SSE API contract → [.prompts/api.md](.prompts/api.md)
- Frontend structure → [.prompts/frontend.md](.prompts/frontend.md)
- Coding conventions & sync checklist → [.prompts/conventions.md](.prompts/conventions.md)
- Architectural decisions (ADR) → [.prompts/decisions.md](.prompts/decisions.md)
- Project history → [.prompts/changelog.md](.prompts/changelog.md)

## Modification sync protocol (mandatory)
Before completing ANY code or config change, run this checklist:

1. Does it introduce a new module / command / protocol? → Update **AGENT.md**.
2. Does it affect any topic in `.prompts/` (architecture, providers, tools, agent-loop, api, frontend, skills, deployment, conventions)? → Update the matching `.prompts/*.md`.
3. Does it change user-visible behavior (startup, configuration, UI, extension recipe)? → Update [README.md](README.md).
4. Append one line to [.prompts/changelog.md](.prompts/changelog.md): `YYYY-MM-DD - one-line summary - touched: A, B, C`.
5. Was it a technical decision with non-trivial trade-offs? → Add an ADR to [.prompts/decisions.md](.prompts/decisions.md) (Context / Decision / Consequences).

The full checklist with examples lives in [.prompts/conventions.md](.prompts/conventions.md).
