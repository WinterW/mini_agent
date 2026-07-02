# Architectural Decision Records

Each ADR follows the **Context / Decision / Consequences** template.

---

## ADR-001: One OpenAI-compatible adapter for five vendors

**Context.** OpenAI, DeepSeek, Qwen, vLLM, and Ollama all expose the same Chat Completions wire format. Maintaining five separate adapters would be redundant and would multiply the surface area for streaming + tool-call bugs.

**Decision.** Use the official `openai` Python SDK with `base_url` overridden via env. One adapter ([mini_agent/providers/openai_compat.py](../mini_agent/providers/openai_compat.py)) covers all five backends.

**Consequences.**
- Pro: ~150 LOC adapter, single bug to fix when the protocol shifts.
- Pro: switching to Ollama is one env var change, no code touch.
- Con: vendor-specific quirks (token usage shapes, JSON mode flags) get exposed only via shared kwargs; if a backend wildly diverges we'll need a dedicated adapter. So far none does.

---

## ADR-002: SSE for streaming, not WebSocket

**Context.** The agent emits an append-only event stream. Bidirectional messaging is rare (only "stop"-style cancellations).

**Decision.** Use Server-Sent Events over plain HTTP for `/api/chat`. Cancellation is signalled by closing the connection.

**Consequences.**
- Pro: works through HTTP/2, browsers, and most reverse proxies with one config tweak (`proxy_buffering off`).
- Pro: trivially representable with `fetch` + `ReadableStream` — no library required.
- Pro: HTTP semantics (4xx / 5xx, headers, cookies) just work.
- Con: out-of-band controls (e.g. send a "stop" event) require an extra route. We don't need it yet.

---

## ADR-003: Reuse SKILL.md as-is rather than invent a format

**Context.** Anthropic Claude Code, Cursor and OpenAI Codex have all converged on a directory containing `SKILL.md` with YAML frontmatter (`name`, `description`, ...) and a body. Inventing a new format would split the ecosystem and waste years of community-curated skills.

**Decision.** Adopt the existing contract verbatim. Tolerate alias spellings (`desc`, `when-to-use`, `allowed_tools`) so we cover all three flavours. Never write a transform step — point at `~/.claude/skills/` and run.

**Consequences.**
- Pro: instant access to thousands of existing skills.
- Pro: any skill we author is portable to other tools.
- Con: we inherit the format's quirks (no schema validation; descriptions drift in style).

---

## ADR-004: Use `load_skill` as a tool, not auto-injection

**Context.** Some agent frameworks dump every skill body into the system prompt. With dozens of skills this blows the context window and hurts reasoning ("attention dilution").

**Decision.** Inject only `name + description` into the system prompt. Let the model call `load_skill(name)` when it judges relevance. Provide `SKILLS_PRELOAD` for the rare always-on case.

**Consequences.**
- Pro: cheap inputs scale to hundreds of skills.
- Pro: makes "skill loaded" a discrete, auditable event.
- Con: relies on the model judging which skill applies; mitigated by clear `description`s.

---

## ADR-005: Multi-stage Docker build on `python:3.12-slim` with `uv`

**Context.** A Docker image is a deployment surface. We want it small, reproducible, and quick to build, with no manual `pip` steps.

**Decision.** Two-stage build: stage 1 uses `uv` to resolve and create the venv from `pyproject.toml` + `uv.lock`; stage 2 only copies the venv and code on top of `python:3.12-slim`, runs as a non-root user with `tini` as PID 1.

**Consequences.**
- Pro: ~180MB image, fast cold-start.
- Pro: `uv.lock` makes the image bit-reproducible.
- Pro: non-root + `tini` aligns with container hardening defaults.
- Con: requires `uv` in CI; trivial install.

---

## ADR-006: Skills are mounted as a volume, never baked into the image

**Context.** Skills are data, not code. They are user-specific, frequently updated, and may include sensitive instructions (private SOPs).

**Decision.** Bind-mount `./skills/` and any user skill directories at runtime. Image stays stateless.

**Consequences.**
- Pro: same image runs against different skill libraries.
- Pro: skill updates don't require rebuilds.
- Pro: easier per-user/tenant separation in shared deployments.
- Con: deploying a snapshot of skills with the app needs a separate volume snapshot (acceptable).

---

## ADR-007: Tool access is explicit and root-bounded

**Context.** A general-purpose agent with file, shell, and HTTP tools is useful locally but risky when left with ambient access to the whole host filesystem or network. The original minimal implementation trusted tool arguments directly.

**Decision.** Constrain filesystem/edit/search tools to `TOOL_WORKSPACE_ROOTS`, resolve symlinks before access, expose tools through `TOOL_MODE` / allow-deny lists, run shell commands from `SHELL_WORKING_DIR` when exposed, and block HTTP fetches to private/local IPs unless explicitly allowed. Domain allowlisting is available through `HTTP_FETCH_ALLOWED_HOSTS`.

**Consequences.**
- Pro: safer defaults for long-running and containerized deployments.
- Pro: one shared policy avoids drift between fs, edit, and search tools.
- Con: tests and advanced local workflows must explicitly add temporary or external work directories to `TOOL_WORKSPACE_ROOTS`.

---

## ADR-008: Memory scope uses tenant/user/app/namespace

**Context.** The memory system must support service-style concurrent users and personal-assistant use without coupling itself to the agent kernel. The previous `namespace`-only model was too weak for user isolation and app-specific memories.

**Decision.** Scope sessions and memories by `tenant_id`, `user_id`, `app`, and `namespace`, each with a personal-assistant default. Stores filter all reads/deletes by scope and provide atomic message append for session writes.

**Consequences.**
- Pro: supports multi-tenant services, per-user data isolation, and app-specific memory for skills such as job recommendation or proposal optimization.
- Pro: personal usage remains simple through defaults.
- Con: public service APIs need scenario orchestrators to translate trusted business scope into memory calls.

---

## ADR-009: Public scenario APIs hide memory scope

**Context.** Service clients are not trusted to choose tenant, app, namespace, or session policy. The memory layer must stay generic, but public APIs should expose only business-safe inputs.

**Decision.** Split public orchestration by scenario. `/api/chat` is the personal assistant endpoint with fixed personal scope. Company-specific service routers live under `services/` and are mounted by `SERVICE_MODULES` so `mini_agent/main.py` and `mini_agent/state.py` stay generic. The zhaopin extension accepts only `user_id`, messages, and `new_session`, while `ZhaopinServiceOrchestrator` fixes `tenant_id=ok`, `app=zhaopin`, `namespace=default`, and resolves the user's current active session.

**Consequences.**
- Pro: public APIs cannot cross memory scope by passing forged tenant/app/namespace values.
- Pro: personal assistant and service behavior can evolve independently.
- Pro: company-specific services can be removed or moved out without touching generic app startup/state.
- Con: each new business scenario needs a small API route and orchestrator facade.

---

## ADR-010: LLM summarization is an outer memory adapter

**Context.** The memory package is intended to remain reusable and independent from the agent kernel and vendor-facing providers. Its original `LLMSummarizer` constructed agent `Message` objects and consumed provider `Event` objects inside `memory/compactor.py`, violating that boundary.

**Decision.** Keep only the provider-neutral `Summarizer` protocol and compaction policy in `mini_agent/memory/`. Move `LLMSummarizer` to `mini_agent/summarizer.py`, where it may depend on both memory's protocol and the agent/provider contract. Compose the adapter in `mini_agent/state.py` and enforce the boundary with an import test.

**Consequences.**
- Pro: `mini_agent/memory/` can be reused with rule-based, remote, or alternate-framework summarizers without importing the agent kernel.
- Pro: provider message/event translation has one explicit composition boundary.
- Pro: future accidental imports from agent/tools/providers into memory fail tests.
- Con: the application has one additional adapter module to wire during startup.

---

## ADR-011: Python package namespace is `mini_agent`

**Context.** The framework is intended to be installed as a dependency inside domain-specific services. A generic top-level package named `app` collides with common FastAPI service layouts and makes path dependencies ambiguous.

**Decision.** Rename the Python package from `app` to `mini_agent`, while keeping the distribution name `mini-agent`.

**Consequences.**
- Pro: downstream services can keep their own `app/` package without import collisions.
- Pro: imports clearly distinguish framework code from service code.
- Con: all internal imports, tests, Docker startup commands, and docs must use `mini_agent.*`.
