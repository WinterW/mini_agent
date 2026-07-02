# syntax=docker/dockerfile:1.7

# ---------- Stage 1: build venv with uv ----------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

RUN pip install --no-cache-dir uv==0.5.0

WORKDIR /app

# Copy lockfile first if it exists; otherwise let uv resolve from pyproject.toml.
COPY pyproject.toml ./
COPY uv.lock* ./

RUN if [ -f uv.lock ]; then \
        uv sync --frozen --no-dev --no-install-project ; \
    else \
        uv sync --no-dev --no-install-project ; \
    fi

COPY mini_agent ./mini_agent
COPY web ./web
COPY README.md ./

RUN if [ -f uv.lock ]; then \
        uv sync --frozen --no-dev ; \
    else \
        uv sync --no-dev ; \
    fi

# ---------- Stage 2: minimal runtime ----------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends tini curl git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -u 10001 -m -s /usr/sbin/nologin agent

WORKDIR /app

COPY --from=builder --chown=agent:agent /app /app

USER agent

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/healthz || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "mini_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
