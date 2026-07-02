"""MemoryManager: high-level facade coordinating session and memory context."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from .compactor import FullContextCompactor
from .models import MemoryEntry, Session
from .protocol import ContextCompactor, MemoryProvider, MemoryStore, Retriever, SessionStore


class MemoryManager:
    """Coordinates SessionStore, MemoryStore, Retriever, and ContextCompactor.

    This is a building block used by Orchestrators. It does not contain
    business logic -- it only knows how to load/save sessions and memories.
    """

    def __init__(
        self,
        sessions: SessionStore,
        memories: MemoryStore | None = None,
        retriever: Retriever | None = None,
        compactor: ContextCompactor | None = None,
        external_provider: MemoryProvider | None = None,
    ) -> None:
        self.sessions = sessions
        self.memories = memories
        self.retriever = retriever
        self.compactor = compactor or FullContextCompactor()
        self.external_provider = external_provider
        self._session_locks: dict[tuple[str, str, str, str, str], asyncio.Lock] = {}
        self._scope_locks: dict[tuple[str, str, str, str], asyncio.Lock] = {}

    async def load_context(
        self,
        session_id: str,
        user_query: str = "",
        namespace: str = "default",
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> tuple[list[dict[str, Any]], str]:
        """Load session history + retrieve relevant memories.

        Returns (history_messages, memory_context_block).
        memory_context_block is a formatted string for system prompt injection.
        """
        session = await self.sessions.get(
            session_id,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
            include_messages=False,
        )
        history: list[dict[str, Any]] = []
        blocks: list[str] = []
        if session is not None:
            compacted = await self.compactor.compact(session, self.sessions)
            history = compacted.history
            if compacted.summary_block:
                blocks.append(compacted.summary_block)

        if user_query:
            memories = await self._search_memories(
                user_query,
                namespace,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
            )
            if memories:
                lines = [f"- [{m.kind}] {m.content}" for m in memories]
                blocks.append("[MEMORIES]\n" + "\n".join(lines) + "\n[/MEMORIES]")

        return history, "\n\n".join(blocks)

    async def save_turn(
        self,
        session_id: str,
        new_messages: list[dict[str, Any]],
        namespace: str = "default",
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> None:
        """Append new messages to a session."""
        key = (tenant_id, user_id, app, namespace, session_id)
        lock = self._session_locks.setdefault(key, asyncio.Lock())
        async with lock:
            await self.sessions.append_messages(
                session_id,
                new_messages,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                namespace=namespace,
            )

    async def create_session(
        self,
        namespace: str = "default",
        title: str = "",
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> Session:
        """Create and persist a new empty session."""
        session = Session(
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
            title=title,
        )
        await self.sessions.save(session)
        return session

    async def get_or_create_current_session(
        self,
        namespace: str = "default",
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        title: str = "",
        new_session: bool = False,
    ) -> tuple[Session, bool]:
        """Return the latest active session for a scope, creating one when needed."""
        key = (tenant_id, user_id, app, namespace)
        lock = self._scope_locks.setdefault(key, asyncio.Lock())
        async with lock:
            active = await self.sessions.list_sessions(
                namespace,
                limit=200,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
                status="active",
            )
            if active and not new_session:
                return active[0], False

            if new_session:
                for session in active:
                    session.status = "archived"
                    await self.sessions.save(session)

            session = await self.create_session(
                namespace=namespace,
                title=title,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
            )
            return session, True

    async def add_memory(self, entry: MemoryEntry) -> str:
        """Add a memory entry to the store."""
        entry.updated_at = time.time()
        if self.external_provider is not None:
            return await self.external_provider.add(
                entry.content,
                entry.namespace,
                entry.metadata,
                tenant_id=entry.tenant_id,
                user_id=entry.user_id,
                app=entry.app,
            )
        if self.memories is not None:
            return await self.memories.add(entry)
        raise RuntimeError("No memory store configured")

    async def search_memories(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 5,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]:
        """Public search interface."""
        return await self._search_memories(
            query,
            namespace,
            limit,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
        )

    async def compact_session(
        self,
        session_id: str,
        namespace: str = "default",
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> Session | None:
        """Run the configured session context compactor and return the current session."""
        session = await self.sessions.get(
            session_id,
            tenant_id=tenant_id,
            user_id=user_id,
            app=app,
            namespace=namespace,
            include_messages=False,
        )
        if session is None:
            return None
        return (await self.compactor.compact(session, self.sessions)).session

    async def _search_memories(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 5,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]:
        if self.external_provider is not None:
            return await self.external_provider.search(
                query,
                namespace,
                limit,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
            )
        if self.retriever is not None:
            return await self.retriever.search(
                query,
                namespace,
                limit,
                tenant_id=tenant_id,
                user_id=user_id,
                app=app,
            )
        return []

    async def extract_memories(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        namespace: str = "default",
    ) -> list[MemoryEntry]:
        """Optional hook for extracting long-term facts. Default: no-op."""
        return []
