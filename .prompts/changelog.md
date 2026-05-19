# Changelog

Newest first. One line per change: `YYYY-MM-DD - summary - touched: a, b, c`.

---

- 2026-05-19 - optimize memory stores with scoped in-memory indexes, full-scope file layout, and SQLite scope-conflict guard - touched: app/memory/stores/**, tests/test_memory.py, README.md, .env.example, .prompts/memory.md, .prompts/changelog.md
- 2026-05-19 - add optional web UI service mode for zhaopin endpoint and align personal session API calls with personal memory scope - touched: web/index.html, tests/test_frontend.py, tests/test_api.py, .prompts/frontend.md, .prompts/changelog.md
- 2026-05-18 - move zhaopin service to optional SERVICE_MODULES extension so main/state remain generic - touched: app/extensions.py, app/config.py, app/main.py, app/state.py, services/zhaopin/**, tests/test_api.py, tests/test_orchestrator.py, README.md, AGENT.md, .env.example, .prompts/**
- 2026-05-18 - split personal assistant and zhaopin service orchestration with server-owned memory scope and current-session policy - touched: app/orchestrators/**, app/api/chat.py, app/api/service_zhaopin.py, app/memory/manager.py, tests/test_orchestrator.py, tests/test_api.py, README.md, AGENT.md, .prompts/**
- 2026-05-18 - upgrade memory isolation to tenant/user/app/namespace with scoped APIs and atomic session append - touched: app/memory/**, app/api/chat.py, app/api/sessions.py, app/orchestrator.py, tests/test_memory.py, tests/test_orchestrator.py, tests/test_api.py, README.md, AGENT.md, .prompts/**
- 2026-05-18 - complete env template with memory/session configuration defaults - touched: .env.example
- 2026-05-18 - harden tools and runtime reliability: workspace-root tool policy, shell/http safety config, concurrent session persistence, in-place skill refresh, SQLite/summary compressor fixes, API validation, safer UI sessions, Docker memory/git support - touched: app/config.py, app/tools/**, app/runner.py, app/orchestrator.py, app/state.py, app/memory/**, app/api/**, web/index.html, Dockerfile, docker-compose.yml, tests/**, README.md, AGENT.md, .prompts/**
- 2026-05-12 - project initialization: agent core, OpenAI-compat + Anthropic providers, fs/shell/http_fetch tools, FastAPI SSE API, single-file Web UI - touched: app/**, web/index.html, tests/**, pyproject.toml, .env.example
- 2026-05-12 - SKILL.md ecosystem support: SkillSource (LocalDir/Git/Http), SkillLoader, SkillRegistry, list_skills/load_skill/run_skill_script tools, allowed-tools intersection, trust-domain enforcement - touched: app/skills/**, app/agent/core.py, app/state.py, .prompts/skills.md
- 2026-05-12 - Docker deployment: multi-stage Dockerfile, docker-compose with optional ollama profile, /healthz endpoint - touched: Dockerfile, .dockerignore, docker-compose.yml, app/api/health.py, .prompts/deployment.md
- 2026-05-12 - documentation system: AGENT.md (progressive disclosure entry) + .prompts/ topical docs + sync protocol - touched: AGENT.md, .prompts/**, README.md
- 2026-05-14 - coding tools: fs_read with line numbers, str_replace/insert_lines/create_file with auto-lint verification, grep/find_files search tools - touched: app/tools/fs.py, app/tools/edit.py, app/tools/search.py, app/tools/__init__.py, tests/test_edit.py, tests/test_search.py
- 2026-05-15 - orchestration layer + tiered memory system: AgentRunner building block, DefaultOrchestrator, MemoryManager with 3 store backends (InMemory/SQLite/File), KeywordRetriever, TruncateCompressor/SummaryCompressor, session/memory REST API, Protocol-based extensibility - touched: app/memory/**, app/runner.py, app/orchestrator.py, app/api/chat.py, app/api/sessions.py, app/state.py, app/main.py, app/config.py, tests/test_memory.py, tests/test_orchestrator.py
