"""Session context compaction strategies."""

from __future__ import annotations

from typing import Any, Protocol

from ..agent.messages import Message
from .models import Session
from .protocol import CompactedContext, SessionStore

_SUMMARY_UNTIL = "summary_until"
DEFAULT_SUMMARY_SYSTEM_PROMPT = (
    "Update the rolling session summary using the existing summary and the new conversation messages. "
    "Preserve important user facts, decisions, tasks, constraints, and unresolved context. Be concise."
)


class Summarizer(Protocol):
    async def summarize(
        self,
        existing_summary: str,
        delta_messages: list[dict[str, Any]],
    ) -> str: ...


class FullContextCompactor:
    """Return the complete session history."""

    async def compact(self, session: Session, store: SessionStore) -> CompactedContext:
        history = list(session.messages)
        if session.message_count and len(history) < session.message_count:
            history = await store.get_messages(
                session.id,
                0,
                -1,
                tenant_id=session.tenant_id,
                user_id=session.user_id,
                app=session.app,
                namespace=session.namespace,
            )
        return CompactedContext(
            history=history,
            summary_block="",
            session=session,
        )


class RecentWindowCompactor:
    """Return only the most recent raw session messages."""

    def __init__(self, keep_messages: int) -> None:
        if keep_messages < 1:
            raise ValueError("keep_messages must be >= 1")
        self.keep_messages = keep_messages

    async def compact(self, session: Session, store: SessionStore) -> CompactedContext:
        history = await store.get_recent_messages(
            session.id,
            self.keep_messages,
            tenant_id=session.tenant_id,
            user_id=session.user_id,
            app=session.app,
            namespace=session.namespace,
        )
        if not history and session.messages:
            history = list(session.messages[-self.keep_messages :])
        return CompactedContext(
            history=history,
            summary_block="",
            session=session,
        )


class SummaryCompactor:
    """Return rolling session summary plus recent raw messages."""

    def __init__(
        self,
        summarizer: Summarizer,
        *,
        trigger_messages: int,
        keep_messages: int,
    ) -> None:
        if keep_messages < 1 or trigger_messages <= keep_messages:
            raise ValueError("trigger_messages must be greater than keep_messages >= 1")
        self.summarizer = summarizer
        self.trigger_messages = trigger_messages
        self.keep_messages = keep_messages

    async def compact(self, session: Session, store: SessionStore) -> CompactedContext:
        message_count = await store.get_message_count(
            session.id,
            tenant_id=session.tenant_id,
            user_id=session.user_id,
            app=session.app,
            namespace=session.namespace,
        )
        summary_until_before = _summary_until(session, message_count)
        should_compact = (
            message_count - summary_until_before >= self.trigger_messages
            and message_count - self.keep_messages > summary_until_before
        )
        session = await self._summarize_if_needed(session, store, message_count)
        summary_until = _summary_until(session, message_count)
        if should_compact and summary_until == summary_until_before:
            history = await store.get_recent_messages(
                session.id,
                self.keep_messages,
                tenant_id=session.tenant_id,
                user_id=session.user_id,
                app=session.app,
                namespace=session.namespace,
            )
        else:
            history = await store.get_messages(
                session.id,
                summary_until,
                -1,
                tenant_id=session.tenant_id,
                user_id=session.user_id,
                app=session.app,
                namespace=session.namespace,
            )
        return CompactedContext(
            history=history,
            summary_block=_summary_block(session.summary),
            session=session,
        )

    async def _summarize_if_needed(
        self,
        session: Session,
        store: SessionStore,
        message_count: int,
    ) -> Session:
        summary_until = _summary_until(session, message_count)
        if message_count - summary_until < self.trigger_messages:
            return session

        new_summary_until = message_count - self.keep_messages
        if new_summary_until <= summary_until:
            return session

        delta = await store.get_messages(
            session.id,
            summary_until,
            new_summary_until - 1,
            tenant_id=session.tenant_id,
            user_id=session.user_id,
            app=session.app,
            namespace=session.namespace,
        )
        try:
            summary = await self.summarizer.summarize(session.summary, delta)
        except Exception:  # noqa: BLE001
            return session
        if not summary:
            return session

        updated = await store.update_summary(
            session.id,
            summary,
            new_summary_until,
            tenant_id=session.tenant_id,
            user_id=session.user_id,
            app=session.app,
            namespace=session.namespace,
        )
        return updated if updated is not None else session


class LLMSummarizer:
    """LLM-backed rolling session summarizer."""

    def __init__(self, provider: Any, *, system_prompt: str = "") -> None:
        self._provider = provider
        self._system_prompt = system_prompt.strip() or DEFAULT_SUMMARY_SYSTEM_PROMPT

    async def summarize(
        self,
        existing_summary: str,
        delta_messages: list[dict[str, Any]],
    ) -> str:
        if not delta_messages:
            return existing_summary
        prompt_msgs = [
            Message("system", self._system_prompt),
            Message("user", _format_summary_prompt(existing_summary, delta_messages)),
        ]
        text_parts: list[str] = []
        async for ev in self._provider.stream(prompt_msgs, []):
            if ev.type == "token":
                text_parts.append(ev.data.get("text", ""))
            elif ev.type in ("done", "error"):
                break
        return "".join(text_parts).strip()


def _summary_block(summary: str) -> str:
    if not summary:
        return ""
    return f"[SESSION SUMMARY]\n{summary}\n[/SESSION SUMMARY]"


def _summary_until(session: Session, message_count: int | None = None) -> int:
    raw = session.metadata.get(_SUMMARY_UNTIL, 0)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    max_value = session.message_count if message_count is None else message_count
    value = max(0, min(value, max_value))
    if value != raw:
        session.metadata[_SUMMARY_UNTIL] = value
    return value


def _format_summary_prompt(existing_summary: str, delta_messages: list[dict[str, Any]]) -> str:
    lines = ["Existing summary:", existing_summary.strip() or "(none)", "", "New messages:"]
    for message in delta_messages:
        role = str(message.get("role", "message"))
        content = str(message.get("content", "")).strip()
        if content:
            lines.append(f"{role}: {content}")
    return "\n".join(lines)
