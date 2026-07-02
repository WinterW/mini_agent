# Deployment

## Local development

```bash
uv sync
cp .env.example .env
# edit .env: set LLM_API_KEY at minimum
uv run uvicorn app.main:app --reload
# open http://localhost:8000
```

`--reload` watches for code changes. Drop the flag for production-ish behavior.

## Docker

The image is built from [Dockerfile](../Dockerfile) (multi-stage, ~180MB). [docker-compose.yml](../docker-compose.yml) wires defaults.

### Three typical configurations

#### 1. App only, talking to host-machine Ollama

```bash
cp .env.example .env       # leave LLM_BASE_URL blank
docker compose up -d --build
```

Compose sets `LLM_BASE_URL=http://host.docker.internal:11434/v1` automatically and adds `extra_hosts: host.docker.internal:host-gateway` for Linux.

#### 2. App + Ollama in containers (one-shot full stack)

```bash
# .env:
#   LLM_BASE_URL=http://ollama:11434/v1
#   LLM_MODEL=qwen2.5
docker compose --profile ollama up -d --build
docker exec mini-agent-ollama ollama pull qwen2.5     # pull a model
```

#### 3. Cloud LLM (OpenAI / Anthropic)

```bash
# .env:
#   LLM_PROVIDER=openai          (or anthropic)
#   LLM_API_KEY=sk-...           (or ANTHROPIC_API_KEY=...)
#   LLM_MODEL=gpt-4o-mini
docker compose up -d --build
```

### Image internals

- Stage 1 (`builder`): `python:3.12-slim` + `uv` builds a venv from `pyproject.toml` and `uv.lock` (if present).
- Stage 2 (`runtime`): `python:3.12-slim` + `tini` + `curl` + `git`, runs as non-root `agent` (uid 10001), exposes 8000. `git` is present so `SKILLS_REPOS` works in containers.
- `HEALTHCHECK` hits `/healthz` every 30s.
- `tini` reaps zombies and forwards signals; `uvicorn` runs as PID 2.

### Volumes

| Mount                                      | Purpose                                         |
|--------------------------------------------|-------------------------------------------------|
| `./skills:/app/skills:ro`                         | Project-local skill folder (read-only).         |
| `${HOME}/.claude/skills:/skills-extra:ro`  | Mount Claude Code skill library directly.       |
| `mini-agent-cache:/home/agent/.cache`      | Persistent cache for git/http skill sources.    |
| `mini-agent-data:/app/data`                | Persistent file/sqlite memory data.             |
| `ollama-data:/root/.ollama` (ollama only)  | Ollama's model store.                           |

Skills are **never** baked into the image (see [decisions.md](decisions.md) ADR-006).

## Reverse proxy & SSE

`/api/chat` and `/api/service/*/chat` are SSE streams — most reverse-proxy defaults break them.

### nginx

```nginx
location /api/chat {
    proxy_pass http://app:8000;
    proxy_http_version 1.1;
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 3600s;
    proxy_set_header Connection "";
}

location /api/service/ {
    proxy_pass http://app:8000;
    proxy_http_version 1.1;
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 3600s;
    proxy_set_header Connection "";
}
```

### Traefik

Default routing works. Just ensure no `compress` middleware (gzip) is applied — it breaks SSE record boundaries.

### Cloudflare / generic CDN

Disable response buffering and any minify/compress feature on this route.

## Production checklist

- [ ] Set a real `LLM_API_KEY` (or `ANTHROPIC_API_KEY`) — never commit secrets; mount via Docker secrets or env.
- [ ] Tighten `SKILLS_TRUSTED_PATHS` to a curated set; do **not** include third-party paths blindly.
- [ ] Set `TOOL_WORKSPACE_ROOTS` to only mounted work directories.
- [ ] Prefer `TOOL_MODE=none` or a tight `TOOL_MODE=allowlist` for service deployments.
- [ ] Use `HTTP_FETCH_ALLOWED_HOSTS` for known-domain fetch workflows; keep `HTTP_FETCH_ALLOW_PRIVATE_IPS=false`.
- [ ] Mount the secrets file read-only.
- [ ] Reverse proxy with TLS termination.
- [ ] Add resource limits (`mem_limit`, `cpus`) in `docker-compose.yml`.
- [ ] Optional: `read_only: true` on the app container, with `tmpfs:` for `/tmp` if needed.
- [ ] Ship logs via `docker compose logs -f app` or a logging driver (fluentd / loki / cloudwatch).
- [ ] Backup the `mini-agent-cache` and (if relevant) `ollama-data` volumes.
- [ ] If exposing publicly: rate-limit `/api/chat`, `/api/service/*/chat`, and `/api/skills/refresh` at the proxy.

## Health & readiness

- `/healthz` — cheap, never calls the LLM. Used as Docker `HEALTHCHECK` and Kubernetes liveness.
- A `/readyz` that does a one-token provider call is left as a v2 enhancement; today, treat the first successful `/api/chat` as readiness.

## Three Ollama topologies

| Topology                                      | `LLM_BASE_URL`                              | Notes                                    |
|-----------------------------------------------|---------------------------------------------|------------------------------------------|
| Host Ollama, app in container                 | `http://host.docker.internal:11434/v1`      | Default. macOS/Windows/Linux supported.  |
| Both in compose (`--profile ollama`)          | `http://ollama:11434/v1`                    | Service-name DNS in compose network.     |
| App + Ollama on host (no Docker)              | `http://localhost:11434/v1`                 | Run `uvicorn` directly.                  |
