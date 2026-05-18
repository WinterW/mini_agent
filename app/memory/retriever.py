"""Built-in retriever implementations."""

from __future__ import annotations

from .models import MemoryEntry
from .protocol import MemoryStore


class KeywordRetriever:
    """Simple keyword/substring retriever over a MemoryStore.

    Searches content and tags for query terms. Zero external dependencies.
    For SQLite backends with FTS5, use SQLiteFTSRetriever instead.
    """

    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    async def search(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 5,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]:
        all_entries = await self._store.list_memories(
            namespace=namespace,
            limit=500,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
        )
        if not query.strip():
            return all_entries[:limit]

        terms = query.lower().split()
        scored: list[tuple[float, MemoryEntry]] = []
        for entry in all_entries:
            score = _score(entry, terms)
            if score > 0:
                scored.append((score, entry))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [entry for _, entry in scored[:limit]]


class SQLiteFTSRetriever:
    """Uses SQLite FTS5 for full-text search. Requires SQLiteMemoryStore."""

    def __init__(self, store: object) -> None:
        self._store = store

    async def search(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 5,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]:
        if not query.strip():
            return []
        return await self._store.fts_search(  # type: ignore[attr-defined]
            query,
            namespace=namespace,
            limit=limit,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
        )


def _score(entry: MemoryEntry, terms: list[str]) -> float:
    """Score an entry by term overlap in content and tags."""
    text = entry.content.lower()
    tag_text = " ".join(entry.tags).lower()
    score = 0.0
    for term in terms:
        if term in text:
            score += 1.0
        if term in tag_text:
            score += 0.5
    return score
