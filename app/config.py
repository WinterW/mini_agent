"""Application settings, loaded from .env / environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    LLM_PROVIDER: str = "openai"
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_BASE_URL: str = ""
    LLM_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""

    MAX_STEPS: int = 10
    TOOL_TIMEOUT: int = 60
    SYSTEM_PROMPT: str = ""
    TOOL_WORKSPACE_ROOTS: str = "."
    TOOL_MODE: str = "all"
    TOOL_ALLOWLIST: str = ""
    TOOL_DENYLIST: str = ""
    SHELL_WORKING_DIR: str = "."
    HTTP_FETCH_ALLOWED_HOSTS: str = ""
    HTTP_FETCH_ALLOW_PRIVATE_IPS: bool = False

    SKILLS_PATHS: str = "./skills"
    SKILLS_REPOS: str = ""
    SKILLS_TRUSTED_PATHS: str = "./skills"
    SKILLS_PRELOAD: str = ""
    SKILL_MAX_INITIAL_LIST: int = 80

    MEMORY_BACKEND: str = ""
    MEMORY_SESSION_BACKEND: str = ""
    MEMORY_LONGTERM_BACKEND: str = ""
    MEMORY_DATA_DIR: str = "./data/memory"
    MEMORY_NAMESPACE: str = "default"
    MEMORY_CONTEXT_STRATEGY: str = "recent"
    MEMORY_CONTEXT_KEEP_MESSAGES: int = 50
    MEMORY_SUMMARY_TRIGGER_MESSAGES: int = 120
    MEMORY_SUMMARY_PROVIDER: str = ""
    MEMORY_SUMMARY_MODEL: str = ""
    MEMORY_SUMMARY_SYSTEM_PROMPT: str = ""
    MEMORY_SUMMARY_PROMPT_FILE: str = ""
    MEMORY_REDIS_URL: str = "redis://localhost:6379/0"
    MEMORY_REDIS_CLUSTER: bool = False
    MEMORY_REDIS_SESSION_TTL_SECONDS: int = 30 * 24 * 60 * 60
    MEMORY_REDIS_REFRESH_TTL_ON_READ: bool = True
    MEMORY_REDIS_MEMORY_TTL_SECONDS: int = 0
    MEMORY_REDIS_SESSION_MESSAGE_CHUNK_SIZE: int = 256
    MEMORY_SESSION_FULL_READ_MAX_MESSAGES: int = 2000
    MEMORY_REDIS_WARN_SESSION_MESSAGES: int = 20_000
    MEMORY_POSTGRES_DSN: str = ""
    MEMORY_POSTGRES_MIN_POOL_SIZE: int = 1
    MEMORY_POSTGRES_MAX_POOL_SIZE: int = 10

    SERVICE_MODULES: str = ""

    HOST: str = "0.0.0.0"
    PORT: int = 8000

    @property
    def skills_paths(self) -> list[Path]:
        return _parse_paths(self.SKILLS_PATHS)

    @property
    def skills_trusted_paths(self) -> list[Path]:
        return _parse_paths(self.SKILLS_TRUSTED_PATHS)

    @property
    def skills_repos(self) -> list[str]:
        return [s.strip() for s in self.SKILLS_REPOS.split(",") if s.strip()]

    @property
    def skills_preload(self) -> list[str]:
        return [s.strip() for s in self.SKILLS_PRELOAD.split(",") if s.strip()]

    @property
    def tool_workspace_roots(self) -> list[Path]:
        return _parse_paths(self.TOOL_WORKSPACE_ROOTS)

    @property
    def tool_allowlist(self) -> set[str]:
        return _parse_csv_set(self.TOOL_ALLOWLIST)

    @property
    def tool_denylist(self) -> set[str]:
        return _parse_csv_set(self.TOOL_DENYLIST)

    @property
    def shell_working_dir(self) -> Path:
        return Path(self.SHELL_WORKING_DIR).expanduser().resolve()

    @property
    def memory_summary_prompt(self) -> str:
        if self.MEMORY_SUMMARY_PROMPT_FILE.strip():
            path = Path(self.MEMORY_SUMMARY_PROMPT_FILE).expanduser()
            return path.read_text(encoding="utf-8").strip()
        return self.MEMORY_SUMMARY_SYSTEM_PROMPT.strip()

    @property
    def http_fetch_allowed_hosts(self) -> set[str]:
        return {s.strip().lower() for s in self.HTTP_FETCH_ALLOWED_HOSTS.split(",") if s.strip()}

    @property
    def service_modules(self) -> list[str]:
        return [s.strip() for s in self.SERVICE_MODULES.split(",") if s.strip()]

    @field_validator("MEMORY_CONTEXT_STRATEGY")
    @classmethod
    def validate_memory_context_strategy(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"full", "recent", "summary"}:
            raise ValueError("MEMORY_CONTEXT_STRATEGY must be one of: full, recent, summary")
        return normalized

    @field_validator("TOOL_MODE")
    @classmethod
    def validate_tool_mode(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"all", "none", "allowlist"}:
            raise ValueError("TOOL_MODE must be one of: all, none, allowlist")
        return normalized

    @model_validator(mode="after")
    def validate_memory_context_config(self) -> Settings:
        if self.MEMORY_CONTEXT_KEEP_MESSAGES < 1:
            raise ValueError("MEMORY_CONTEXT_KEEP_MESSAGES must be >= 1")
        if self.MEMORY_REDIS_SESSION_TTL_SECONDS < 0:
            raise ValueError("MEMORY_REDIS_SESSION_TTL_SECONDS must be >= 0")
        if self.MEMORY_REDIS_MEMORY_TTL_SECONDS < 0:
            raise ValueError("MEMORY_REDIS_MEMORY_TTL_SECONDS must be >= 0")
        if self.MEMORY_REDIS_SESSION_MESSAGE_CHUNK_SIZE < 1:
            raise ValueError("MEMORY_REDIS_SESSION_MESSAGE_CHUNK_SIZE must be >= 1")
        if self.MEMORY_SESSION_FULL_READ_MAX_MESSAGES < 0:
            raise ValueError("MEMORY_SESSION_FULL_READ_MAX_MESSAGES must be >= 0")
        if self.MEMORY_REDIS_WARN_SESSION_MESSAGES < 0:
            raise ValueError("MEMORY_REDIS_WARN_SESSION_MESSAGES must be >= 0")
        if self.MEMORY_POSTGRES_MIN_POOL_SIZE < 1:
            raise ValueError("MEMORY_POSTGRES_MIN_POOL_SIZE must be >= 1")
        if self.MEMORY_POSTGRES_MAX_POOL_SIZE < self.MEMORY_POSTGRES_MIN_POOL_SIZE:
            raise ValueError("MEMORY_POSTGRES_MAX_POOL_SIZE must be >= MEMORY_POSTGRES_MIN_POOL_SIZE")
        if (
            self.MEMORY_CONTEXT_STRATEGY == "summary"
            and self.MEMORY_SUMMARY_TRIGGER_MESSAGES <= self.MEMORY_CONTEXT_KEEP_MESSAGES
        ):
            raise ValueError("MEMORY_SUMMARY_TRIGGER_MESSAGES must be greater than MEMORY_CONTEXT_KEEP_MESSAGES")
        return self


def _parse_paths(value: str) -> list[Path]:
    """Split a colon- or comma-separated path list and expand ~ / env vars."""
    if not value:
        return []
    raw = value.replace(",", ":")
    out: list[Path] = []
    for piece in raw.split(":"):
        piece = piece.strip()
        if not piece:
            continue
        out.append(Path(piece).expanduser().resolve())
    return out


def _parse_csv_set(value: str) -> set[str]:
    return {s.strip() for s in value.split(",") if s.strip()}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
