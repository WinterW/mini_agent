"""Store factory: create backend instances by name."""

from __future__ import annotations

from pathlib import Path

from ..protocol import MemoryStore, SessionStore


def create_stores(
    backend: str,
    data_dir: str = "./data/memory",
) -> tuple[SessionStore, MemoryStore]:
    """Create a (SessionStore, MemoryStore) pair for the given backend name."""
    if backend == "memory":
        from .memory_store import InMemoryMemoryStore, InMemorySessionStore
        return InMemorySessionStore(), InMemoryMemoryStore()

    if backend == "sqlite":
        from .sqlite_store import SQLiteMemoryStore, SQLiteSessionStore
        db = Path(data_dir) / "memory.db"
        return SQLiteSessionStore(db), SQLiteMemoryStore(db)

    if backend == "file":
        from .file_store import FileMemoryStore, FileSessionStore
        return FileSessionStore(data_dir), FileMemoryStore(data_dir)

    raise ValueError(f"Unknown memory backend: {backend!r}. Choose from: memory, sqlite, file")
