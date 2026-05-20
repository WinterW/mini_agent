"""Store factory: create backend instances by name."""

from __future__ import annotations

from pathlib import Path

from ..protocol import MemoryStore, SessionStore


def create_stores(
    backend: str,
    data_dir: str = "./data/memory",
    redis_url: str = "redis://localhost:6379/0",
    redis_cluster: bool = False,
) -> tuple[SessionStore, MemoryStore]:
    """Create a (SessionStore, MemoryStore) pair for the given backend name."""
    return (
        create_session_store(backend, data_dir, redis_url, redis_cluster),
        create_memory_store(backend, data_dir, redis_url, redis_cluster),
    )


def create_session_store(
    backend: str,
    data_dir: str = "./data/memory",
    redis_url: str = "redis://localhost:6379/0",
    redis_cluster: bool = False,
) -> SessionStore:
    """Create a SessionStore backend."""
    if backend == "memory":
        from .memory_store import InMemorySessionStore
        return InMemorySessionStore()

    if backend == "sqlite":
        from .sqlite_store import SQLiteSessionStore
        db = Path(data_dir) / "memory.db"
        return SQLiteSessionStore(db)

    if backend == "file":
        from .file_store import FileSessionStore
        return FileSessionStore(data_dir)

    if backend == "redis":
        RedisMemoryStore, RedisSessionStore = _import_redis_stores()
        return RedisSessionStore(url=redis_url, cluster=redis_cluster)

    raise ValueError(
        f"Unknown memory backend: {backend!r}. Choose from: memory, sqlite, file, redis"
    )


def create_memory_store(
    backend: str,
    data_dir: str = "./data/memory",
    redis_url: str = "redis://localhost:6379/0",
    redis_cluster: bool = False,
) -> MemoryStore:
    """Create a MemoryStore backend."""
    if backend == "memory":
        from .memory_store import InMemoryMemoryStore
        return InMemoryMemoryStore()

    if backend == "sqlite":
        from .sqlite_store import SQLiteMemoryStore
        db = Path(data_dir) / "memory.db"
        return SQLiteMemoryStore(db)

    if backend == "file":
        from .file_store import FileMemoryStore
        return FileMemoryStore(data_dir)

    if backend == "redis":
        RedisMemoryStore, RedisSessionStore = _import_redis_stores()
        return RedisMemoryStore(url=redis_url, cluster=redis_cluster)

    raise ValueError(
        f"Unknown memory backend: {backend!r}. Choose from: memory, sqlite, file, redis"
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
