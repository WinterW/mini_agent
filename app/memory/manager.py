"""MemoryManager: high-level facade coordinating session, memory, and compression."""

from __future__ import annotations

import time
from typing import Any

from .models import MemoryEntry, Session
from .protocol import Compressor, MemoryProvider, MemoryStore, Retriever, SessionStore


class MemoryManager:
    """Coordinates SessionStore, MemoryStore, Retriever, and Compressor.

    This is a building block used by Orchestrators. It does not contain
    business logic -- it only knows how to load/save sessions and memories.
    """

    def __init__(
        self,
        sessions: SessionStore,
        memories: MemoryStore | None = None,
        retriever: Retriever | None = None,
        compressor: Compressor | None = None,
        external_provider: MemoryProvider | None = None,
        max_context_messages: int = 50,
    ) -> None:
        self.sessions = sessions
        self.memories = memories
        self.retriever = retriever
        self.compressor = compressor
        self.external_provider = external_provider
        self.max_context_messages = max_context_messages

    async def load_context(
        self,
        session_id: str,
        user_query: str = "",
        namespace: str = "default",
    ) -> tuple[list[dict[str, Any]], str]:
        """Load session history + retrieve relevant memories.

        Returns (history_messages, memory_context_block).
        memory_context_block is a formatted string for system prompt injection.
        """
        session = await self.sessions.get(session_id)
        history: list[dict[str, Any]] = []
        if session is not None:
            history = list(session.messages)

        memory_block = ""
        if user_query:
            memories = await self._search_memories(user_query, namespace)
            if memories:
                lines = [f"- [{m.kind}] {m.content}" for m in memories]
                memory_block = "[MEMORIES]\n" + "\n".join(lines) + "\n[/MEMORIES]"

        return history, memory_block

    async def save_turn(
        self,
        session_id: str,
        new_messages: list[dict[str, Any]],
        namespace: str = "default",
    ) -> None:
        """Append new messages to a session, compress if needed, then save."""
        session = await self.sessions.get(session_id)
        if session is None:
            session = Session(id=session_id, namespace=namespace)

        session.messages.extend(new_messages)
        session.message_count += len(new_messages)
        session.updated_at = time.time()

        if not session.title and new_messages:
            for m in new_messages:
                if m.get("role") == "user" and m.get("content"):
                    session.title = m["content"][:60]
                    break

        await self._compress_if_needed(session)
        await self.sessions.save(session)

    async def create_session(self, namespace: str = "default", title: str = "") -> Session:
        """Create and persist a new empty session."""
        session = Session(namespace=namespace, title=title)
        await self.sessions.save(session)
        return session

    async def add_memory(self, entry: MemoryEntry) -> str:
        """Add a memory entry to the store."""
        if self.external_provider is not None:
            return await self.external_provider.add(
                entry.content, entry.namespace, entry.metadata,
            )
        if self.memories is not None:
            return await self.memories.add(entry)
        raise RuntimeError("No memory store configured")

    async def search_memories(
        self, query: str, namespace: str = "default", limit: int = 5,
    ) -> list[MemoryEntry]:
        """Public search interface."""
        return await self._search_memories(query, namespace, limit)

    async def _search_memories(
        self, query: str, namespace: str = "default", limit: int = 5,
    ) -> list[MemoryEntry]:
        if self.external_provider is not None:
            return await self.external_provider.search(query, namespace, limit)
        if self.retriever is not None:
            return await self.retriever.search(query, namespace, limit)
        return []

    async def _compress_if_needed(self, session: Session) -> None:
        if self.compressor is None:
            return
        non_system = [m for m in session.messages if m.get("role") != "system"]
        if len(non_system) <= self.max_context_messages:
            return

        max_tokens = self.max_context_messages * 200
        kept, summary = await self.compressor.compress(session.messages, max_tokens)
        session.messages = kept
        if summary:
            session.summary = summary

    async def extract_memories(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        namespace: str = "default",
    ) -> list[MemoryEntry]:
        """Optional hook for extracting long-term facts. Default: no-op."""
        return []
