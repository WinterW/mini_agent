"""Store factory: create backend instances by name."""

from __future__ import annotations

from pathlib import Path

from ..protocol import MemoryStore, SessionStore


def _backend_dir(data_dir: str, backend: str) -> Path:
    return Path(data_dir) / backend


def create_stores(
    backend: str,
    data_dir: str = "./data/memory",
    redis_url: str = "redis://localhost:6379/0",
    redis_cluster: bool = False,
    redis_session_ttl_seconds: int = 30 * 24 * 60 * 60,
    redis_refresh_ttl_on_read: bool = True,
    redis_session_message_chunk_size: int = 256,
    session_full_read_max_messages: int = 2000,
    redis_warn_session_messages: int = 20_000,
    redis_memory_ttl_seconds: int = 0,
    postgres_dsn: str = "",
    postgres_min_pool_size: int = 1,
    postgres_max_pool_size: int = 10,
) -> tuple[SessionStore, MemoryStore]:
    """Create a (SessionStore, MemoryStore) pair for the given backend name."""
    return (
        create_session_store(
            backend,
            data_dir,
            redis_url,
            redis_cluster,
            redis_session_ttl_seconds,
            redis_refresh_ttl_on_read,
            redis_session_message_chunk_size,
            session_full_read_max_messages,
            redis_warn_session_messages,
            postgres_dsn,
            postgres_min_pool_size,
            postgres_max_pool_size,
        ),
        create_memory_store(
            backend,
            data_dir,
            redis_url,
            redis_cluster,
            redis_memory_ttl_seconds,
            postgres_dsn,
            postgres_min_pool_size,
            postgres_max_pool_size,
        ),
    )


def create_session_store(
    backend: str,
    data_dir: str = "./data/memory",
    redis_url: str = "redis://localhost:6379/0",
    redis_cluster: bool = False,
    redis_session_ttl_seconds: int = 30 * 24 * 60 * 60,
    redis_refresh_ttl_on_read: bool = True,
    redis_session_message_chunk_size: int = 256,
    session_full_read_max_messages: int = 2000,
    redis_warn_session_messages: int = 20_000,
    postgres_dsn: str = "",
    postgres_min_pool_size: int = 1,
    postgres_max_pool_size: int = 10,
) -> SessionStore:
    """Create a SessionStore backend."""
    if backend == "memory":
        from .memory_store import InMemorySessionStore
        return InMemorySessionStore()

    if backend == "sqlite":
        from .sqlite_store import SQLiteSessionStore
        db = _backend_dir(data_dir, backend) / "memory.db"
        return SQLiteSessionStore(db)

    if backend == "file":
        from .file_store import FileSessionStore
        return FileSessionStore(_backend_dir(data_dir, backend))

    if backend == "redis":
        _RedisMemoryStore, RedisSessionStore = _import_redis_stores()
        return RedisSessionStore(
            url=redis_url,
            cluster=redis_cluster,
            session_ttl_seconds=redis_session_ttl_seconds,
            refresh_ttl_on_read=redis_refresh_ttl_on_read,
            message_chunk_size=redis_session_message_chunk_size,
            full_read_max_messages=session_full_read_max_messages,
            warn_session_messages=redis_warn_session_messages,
        )

    if backend == "postgres":
        _PostgresMemoryStore, PostgresSessionStore = _import_postgres_stores()
        return PostgresSessionStore(
            dsn=postgres_dsn,
            min_pool_size=postgres_min_pool_size,
            max_pool_size=postgres_max_pool_size,
        )

    raise ValueError(
        f"Unknown memory backend: {backend!r}. Choose from: memory, sqlite, file, redis, postgres"
    )


def create_memory_store(
    backend: str,
    data_dir: str = "./data/memory",
    redis_url: str = "redis://localhost:6379/0",
    redis_cluster: bool = False,
    redis_memory_ttl_seconds: int = 0,
    postgres_dsn: str = "",
    postgres_min_pool_size: int = 1,
    postgres_max_pool_size: int = 10,
) -> MemoryStore:
    """Create a MemoryStore backend."""
    if backend == "memory":
        from .memory_store import InMemoryMemoryStore
        return InMemoryMemoryStore()

    if backend == "sqlite":
        from .sqlite_store import SQLiteMemoryStore
        db = _backend_dir(data_dir, backend) / "memory.db"
        return SQLiteMemoryStore(db)

    if backend == "file":
        from .file_store import FileMemoryStore
        return FileMemoryStore(_backend_dir(data_dir, backend))

    if backend == "redis":
        RedisMemoryStore, _RedisSessionStore = _import_redis_stores()
        return RedisMemoryStore(
            url=redis_url,
            cluster=redis_cluster,
            memory_ttl_seconds=redis_memory_ttl_seconds,
        )

    if backend == "postgres":
        PostgresMemoryStore, _PostgresSessionStore = _import_postgres_stores()
        return PostgresMemoryStore(
            dsn=postgres_dsn,
            min_pool_size=postgres_min_pool_size,
            max_pool_size=postgres_max_pool_size,
        )

    raise ValueError(
        f"Unknown memory backend: {backend!r}. Choose from: memory, sqlite, file, redis, postgres"
    )


def _import_redis_stores():
    try:
        from .redis_store import RedisMemoryStore, RedisSessionStore
    except ModuleNotFoundError as exc:
        if exc.name == "redis":
            raise RuntimeError(
                "Redis memory backend requires redis>=5.0. "
                "Install with `uv sync --extra redis` or `uv run --extra redis ...`."
            ) from exc
        raise
    return RedisMemoryStore, RedisSessionStore


def _import_postgres_stores():
    try:
        from .postgres_store import PostgresMemoryStore, PostgresSessionStore
    except ModuleNotFoundError as exc:
        if exc.name == "asyncpg":
            raise RuntimeError(
                "PostgreSQL memory backend requires asyncpg>=0.30. "
                "Install with `uv sync --extra postgres` or `uv run --extra postgres ...`."
            ) from exc
        raise
    return PostgresMemoryStore, PostgresSessionStore
