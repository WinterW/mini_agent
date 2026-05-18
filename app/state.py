"""Process-global mutable state.

Manages lifecycle for:
- SkillRegistry (skill discovery)
- MemoryManager (session + memory system, optional)
- DefaultOrchestrator (built-in orchestration)
- PersonalAssistantOrchestrator (built-in web scenario)
- AgentRunner (core agent execution)
"""

from __future__ import annotations

import logging

from .config import get_settings
from .memory import MemoryManager, TruncateCompressor
from .memory.retriever import KeywordRetriever, SQLiteFTSRetriever
from .orchestrator import DefaultOrchestrator
from .orchestrators import PersonalAssistantOrchestrator
from .runner import AgentRunner
from .skills.loader import SkillLoader
from .skills.registry import SkillRegistry
from .skills.source import GitSource, LocalDirSource, SkillSource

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

    if not settings.MEMORY_BACKEND:
        logger.info("memory system disabled (MEMORY_BACKEND is empty)")
        _memory_manager = None
        _default_orchestrator = None
        _personal_orchestrator = None
        return None

    from .memory.stores import create_stores

    session_store, memory_store = create_stores(
        settings.MEMORY_BACKEND, settings.MEMORY_DATA_DIR,
    )

    if settings.MEMORY_BACKEND == "sqlite":
        retriever = SQLiteFTSRetriever(memory_store)
    else:
        retriever = KeywordRetriever(memory_store)

    compressor = None
    if settings.MEMORY_COMPRESSOR == "truncate":
        compressor = TruncateCompressor()
    elif settings.MEMORY_COMPRESSOR == "summary":
        from .memory import SummaryCompressor
        from .providers import get_provider
        compressor = SummaryCompressor(get_provider())

    _memory_manager = MemoryManager(
        sessions=session_store,
        memories=memory_store,
        retriever=retriever,
        compressor=compressor,
        max_context_messages=settings.MEMORY_MAX_CONTEXT_MESSAGES,
    )
    logger.info("memory system initialized: backend=%s", settings.MEMORY_BACKEND)
    _default_orchestrator = None
    _personal_orchestrator = None
    return _memory_manager


# ── Runner + Orchestrator ────────────────────────────────────────────

def get_agent_runner() -> AgentRunner:
    global _agent_runner
    if _agent_runner is None:
        settings = get_settings()
        _agent_runner = AgentRunner(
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
