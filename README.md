# Mini Agent

> A minimal but complete general-purpose LLM agent: Python + FastAPI + a single-file Web UI.
> Multi-provider, tool-using, streaming, and ready to consume the SKILL.md ecosystem.

> Contributors and coding agents — read [AGENT.md](AGENT.md) and [.prompts/conventions.md](.prompts/conventions.md) before making changes.

## Features

- **Multi-provider, low coupling.** OpenAI, Anthropic, OpenAI-compatible (DeepSeek / Qwen / vLLM), and local Ollama — all behind a single 1-method `LLMProvider` protocol.
- **Tool calling.** `shell`, `fs_read` / `fs_write` / `fs_list`, `str_replace` / `insert_lines` / `create_file`, `grep` / `find_files`, `http_fetch` ship built-in. Edit tools auto-verify code with lint. Adding a new tool is a single `@tool`-decorated function (auto JSON-Schema from type annotations).
- **Streaming end-to-end.** SSE from the model all the way to the browser, including token deltas, tool calls, and tool results.
- **SKILL.md ecosystem.** Drop in any directory of `SKILL.md` files (Claude Code / Cursor / Codex compatible). Skills are listed in the system prompt and loaded on demand by the model. Trust domains and `allowed-tools` provide a sane safety floor.
- **One-file UI.** `web/index.html` — no build, no framework, ~330 lines.
- **Docker-first deployment.** Multi-stage `python:3.12-slim` image, `docker compose up -d --build`, optional `--profile ollama` for a self-contained stack.

## Quick start

### 1) Local

```bash
git clone <this repo> mini_agent && cd mini_agent
uv sync
cp .env.example .env
# edit .env — set LLM_API_KEY (or use Ollama, see below)
uv run uvicorn app.main:app --reload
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

Create `app/tools/my_tool.py`:

```python
from .registry import tool

@tool
def my_tool(target: str, count: int = 1) -> str:
    """One-line description shown to the model."""
    return f"did {count}x: {target}"
```

Then add `from . import my_tool` to [app/tools/\_\_init\_\_.py](app/tools/__init__.py). Restart. Done — the model sees it on the next chat call.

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
app/
  agent/          # core loop, message/event model, prompts (no LLM SDK imports)
  providers/      # OpenAICompat + Anthropic adapters (the only place SDKs are imported)
  tools/          # @tool registry + built-in tools
  skills/         # SKILL.md discovery, registry, and tool surface
  api/            # FastAPI routes (SSE chat, health, skills, tools)
  main.py         # FastAPI app with lifespan + static UI mount
web/index.html    # single-file Web UI
tests/            # pytest + pytest-asyncio
.prompts/         # topical docs (architecture, providers, tools, skills, deployment, ...)
AGENT.md          # progressive-disclosure entry for coding agents
```

Detailed map: [.prompts/architecture.md](.prompts/architecture.md).

## Development

```bash
uv sync
uv run pytest                # 27 tests, ~1s
uv run ruff check app tests
uv run uvicorn app.main:app --reload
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
| `/api/chat`                 | POST   | SSE chat stream                             |
| `/api/tools`                | GET    | List registered tools                       |
| `/api/skills`               | GET    | List discovered skills                      |
| `/api/skills/refresh`       | POST   | Re-scan all skill sources                   |
| `/healthz`                  | GET    | Liveness probe                              |

Full contract: [.prompts/api.md](.prompts/api.md).

## Documentation

For users: this README is the front door.
For coding agents and contributors: [AGENT.md](AGENT.md) is the progressive-disclosure entry. From there:

- [.prompts/architecture.md](.prompts/architecture.md)
- [.prompts/agent-loop.md](.prompts/agent-loop.md)
- [.prompts/providers.md](.prompts/providers.md)
- [.prompts/tools.md](.prompts/tools.md)
- [.prompts/skills.md](.prompts/skills.md)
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
