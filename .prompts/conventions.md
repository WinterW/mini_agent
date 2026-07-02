# Conventions

## Coding

- Python ≥ 3.11 only. Use `from __future__ import annotations` everywhere.
- Type-annotate every public function. Internal helpers can skip if obvious.
- Prefer `dataclass` over `pydantic.BaseModel` for internal value objects (cheaper, fewer deps in critical paths). Pydantic is reserved for HTTP I/O.
- One module = one purpose. If a file approaches 300 lines, consider splitting.
- `from __future__ import annotations` so all type hints are stringified — no runtime cost.
- Keep imports ordered (stdlib, third-party, first-party). `ruff` enforces this.
- Avoid global mutable state outside [mini_agent/state.py](../mini_agent/state.py).

## Module boundaries

| Layer           | May import                                                       |
|-----------------|------------------------------------------------------------------|
| `mini_agent/agent/`    | `mini_agent/agent/messages.py`, `mini_agent/tools/registry`                    |
| `mini_agent/providers/`| `openai`, `anthropic`, `mini_agent/agent/messages.py`                   |
| `mini_agent/tools/`    | stdlib, `httpx`. **Not** `mini_agent/agent/`, **not** vendor SDKs.      |
| `mini_agent/skills/`   | `mini_agent/tools/registry`, stdlib, `yaml`                             |
| `mini_agent/api/`      | everything; only HTTP concerns                                   |

Import direction is one-way. Cycles are bugs.

## Errors

- Tools raise `ToolError` for recoverable, model-visible failures.
- Providers translate transport errors to `Event("error", message)`.
- The Agent loop catches unexpected exceptions inside tool invocations and surfaces them to the model as `ERROR: ...`.

## Logging

`logging` from stdlib, configured in [mini_agent/main.py](../mini_agent/main.py). One logger per module: `logger = logging.getLogger(__name__)`. No prints in library code.

## Tests

- `pytest` + `pytest-asyncio` in `auto` mode (already in `pyproject.toml`).
- Tests live under `tests/` and mirror the `mini_agent/` layout.
- Provider tests use the `ScriptedProvider` mock — never hit a real LLM in CI.
- Avoid global state leakage: use `tmp_path`, bind `ContextVar`s with explicit reset.

## Sync checklist (run before completing any change)

- [ ] New module / public command / new protocol? → Update [AGENT.md](../AGENT.md).
- [ ] Architecture / data flow change? → Update [.prompts/architecture.md](architecture.md).
- [ ] New / changed provider? → Update [.prompts/providers.md](providers.md) and [README.md](../README.md).
- [ ] New / changed tool? → Update [.prompts/tools.md](tools.md).
- [ ] Agent loop semantics change? → Update [.prompts/agent-loop.md](agent-loop.md).
- [ ] HTTP contract change? → Update [.prompts/api.md](api.md).
- [ ] UI change? → Update [.prompts/frontend.md](frontend.md).
- [ ] Skill subsystem change? → Update [.prompts/skills.md](skills.md).
- [ ] Deployment / env / Docker change? → Update [.prompts/deployment.md](deployment.md) and the README "Docker" section.
- [ ] **Always**: append a one-line entry to [.prompts/changelog.md](changelog.md) (date + summary + touched files).
- [ ] **If a real decision was made** (technology choice, trade-off, denial): add an ADR to [.prompts/decisions.md](decisions.md).

The same checklist is summarized at the bottom of [AGENT.md](../AGENT.md) — keep them in lockstep.

## Example: adding a new built-in tool

1. Edit [mini_agent/tools/](../mini_agent/tools/) — see [tools.md](tools.md).
2. Run `uv run pytest tests/test_tools.py`.
3. Update [.prompts/tools.md](tools.md) "Built-in tools" table.
4. `echo "$(date -I) - add tool foo - touched: mini_agent/tools/foo.py, .prompts/tools.md" >> .prompts/changelog.md`.
