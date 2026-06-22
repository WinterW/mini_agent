"""Process-global mutable state.

Manages lifecycle for:
- SkillRegistry (skill discovery)
- MemoryManager (session + memory system, optional)
- DefaultOrchestrator (built-in orchestration)
- PersonalAssistantOrchestrator (built-in web scenario)
- AgentRunner (core agent execution)
"""

from __future__ import annotations

import inspect
import logging

from .config import get_settings
from .memory import (
    FullContextCompactor,
    MemoryManager,
    RecentWindowCompactor,
    SummaryCompactor,
)
from .memory.retriever import KeywordRetriever, SQLiteFTSRetriever
from .orchestrator import DefaultOrchestrator
from .orchestrators import PersonalAssistantOrchestrator
from .runner import AgentRunner
from .skills.loader import SkillLoader
from .skills.registry import SkillRegistry
from .skills.source import GitSource, LocalDirSource, SkillSource
from .summarizer import LLMSummarizer
from .tools import configured_registry

logger = logging.getLogger(__name__)

_skill_registry: SkillRegistry | None = None
_memory_manager: MemoryManager | None = None
_default_orchestrator: DefaultOrchestrator | None = None
_personal_orchestrator: PersonalAssistantOrchestrator | None = None
_agent_runner: AgentRunner | None = None


# ── Skills ───────────────────────────────────────────────────────────

def get_skill_registry() -> SkillRegistry | None:
    return _skill_registry


def _build_sources() -> list[SkillSource]:
    s = get_settings()
    sources: list[SkillSource] = [LocalDirSource(p) for p in s.skills_paths]
    sources.extend(GitSource(url) for url in s.skills_repos)
    return sources


async def init_skills() -> int:
    """Discover and load all skills. Returns total count."""
    global _skill_registry
    settings = get_settings()
    loader = SkillLoader(trusted_roots=settings.skills_trusted_paths)

    pairs = []
    for source in _build_sources():
        try:
            root = await source.sync()
        except Exception as exc:  # noqa: BLE001
            logger.warning("skill source %s sync failed: %s", source.id, exc)
            continue
        pairs.append((source.id, root))

    records = loader.load_from_paths(pairs)
    if _skill_registry is None:
        _skill_registry = SkillRegistry(records)
    else:
        _skill_registry.replace(records)
    logger.info("loaded %d skills from %d sources", len(records), len(pairs))
    return len(records)


async def refresh_skills() -> int:
    return await init_skills()


# ── Memory ───────────────────────────────────────────────────────────

def get_memory_manager() -> MemoryManager | None:
    return _memory_manager


def init_memory() -> MemoryManager | None:
    """Initialize the memory system based on config. Returns None if disabled."""
    global _memory_manager, _default_orchestrator, _personal_orchestrator
    settings = get_settings()

    session_backend = settings.MEMORY_SESSION_BACKEND or settings.MEMORY_BACKEND
    longterm_backend = settings.MEMORY_LONGTERM_BACKEND or settings.MEMORY_BACKEND

    if not session_backend:
        logger.info("memory system disabled (MEMORY_BACKEND is empty)")
        _memory_manager = None
        _default_orchestrator = None
        _personal_orchestrator = None
        return None

    from .memory.stores import create_memory_store, create_session_store

    session_store = create_session_store(
        session_backend, settings.MEMORY_DATA_DIR,
        redis_url=settings.MEMORY_REDIS_URL,
        redis_cluster=settings.MEMORY_REDIS_CLUSTER,
        redis_session_ttl_seconds=settings.MEMORY_REDIS_SESSION_TTL_SECONDS,
        redis_refresh_ttl_on_read=settings.MEMORY_REDIS_REFRESH_TTL_ON_READ,
        redis_session_message_chunk_size=settings.MEMORY_REDIS_SESSION_MESSAGE_CHUNK_SIZE,
        session_full_read_max_messages=settings.MEMORY_SESSION_FULL_READ_MAX_MESSAGES,
        redis_warn_session_messages=settings.MEMORY_REDIS_WARN_SESSION_MESSAGES,
        postgres_dsn=settings.MEMORY_POSTGRES_DSN,
        postgres_min_pool_size=settings.MEMORY_POSTGRES_MIN_POOL_SIZE,
        postgres_max_pool_size=settings.MEMORY_POSTGRES_MAX_POOL_SIZE,
    )
    memory_store = None
    if longterm_backend:
        memory_store = create_memory_store(
            longterm_backend, settings.MEMORY_DATA_DIR,
            redis_url=settings.MEMORY_REDIS_URL,
            redis_cluster=settings.MEMORY_REDIS_CLUSTER,
            redis_memory_ttl_seconds=settings.MEMORY_REDIS_MEMORY_TTL_SECONDS,
            postgres_dsn=settings.MEMORY_POSTGRES_DSN,
            postgres_min_pool_size=settings.MEMORY_POSTGRES_MIN_POOL_SIZE,
            postgres_max_pool_size=settings.MEMORY_POSTGRES_MAX_POOL_SIZE,
        )

    if longterm_backend == "sqlite" and memory_store is not None:
        retriever = SQLiteFTSRetriever(memory_store)
    elif memory_store is not None:
        retriever = KeywordRetriever(memory_store)
    else:
        retriever = None

    if settings.MEMORY_CONTEXT_STRATEGY == "full":
        compactor = FullContextCompactor()
    elif settings.MEMORY_CONTEXT_STRATEGY == "recent":
        compactor = RecentWindowCompactor(settings.MEMORY_CONTEXT_KEEP_MESSAGES)
    else:
        from .providers import get_provider

        compactor = SummaryCompactor(
            LLMSummarizer(
                get_provider(
                    settings.MEMORY_SUMMARY_PROVIDER or settings.LLM_PROVIDER,
                    model=settings.MEMORY_SUMMARY_MODEL or settings.LLM_MODEL,
                ),
                system_prompt=settings.memory_summary_prompt,
            ),
            trigger_messages=settings.MEMORY_SUMMARY_TRIGGER_MESSAGES,
            keep_messages=settings.MEMORY_CONTEXT_KEEP_MESSAGES,
        )

    _memory_manager = MemoryManager(
        sessions=session_store,
        memories=memory_store,
        retriever=retriever,
        compactor=compactor,
    )
    logger.info(
        "memory system initialized: session_backend=%s longterm_backend=%s",
        session_backend,
        longterm_backend or "disabled",
    )
    _default_orchestrator = None
    _personal_orchestrator = None
    return _memory_manager


async def close_memory() -> None:
    """Close memory store resources held by the process."""
    global _memory_manager, _default_orchestrator, _personal_orchestrator
    if _memory_manager is None:
        return

    stores = (_memory_manager.sessions, _memory_manager.memories)
    for store in stores:
        close = getattr(store, "close", None)
        if close is None:
            continue
        result = close()
        if inspect.isawaitable(result):
            await result

    _memory_manager = None
    _default_orchestrator = None
    _personal_orchestrator = None


# ── Runner + Orchestrator ────────────────────────────────────────────

def get_agent_runner() -> AgentRunner:
    global _agent_runner
    if _agent_runner is None:
        settings = get_settings()
        _agent_runner = AgentRunner(
            tool_registry=configured_registry(),
            skill_registry=get_skill_registry(),
            default_provider=settings.LLM_PROVIDER,
            default_model=settings.LLM_MODEL,
            max_steps=settings.MAX_STEPS,
            tool_timeout=settings.TOOL_TIMEOUT,
            skill_index_limit=settings.SKILL_MAX_INITIAL_LIST,
            skill_preload=settings.skills_preload,
        )
    return _agent_runner


def get_default_orchestrator() -> DefaultOrchestrator:
    global _default_orchestrator
    if _default_orchestrator is None:
        _default_orchestrator = DefaultOrchestrator(
            runner=get_agent_runner(),
            memory=get_memory_manager(),
        )
    return _default_orchestrator


def get_personal_orchestrator() -> PersonalAssistantOrchestrator:
    global _personal_orchestrator
    if _personal_orchestrator is None:
        _personal_orchestrator = PersonalAssistantOrchestrator(
            runner=get_agent_runner(),
            memory=get_memory_manager(),
        )
    return _personal_orchestrator
