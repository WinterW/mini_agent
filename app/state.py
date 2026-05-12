"""Process-global mutable state.

Currently only houses the :class:`SkillRegistry` so multiple requests share a
single discovered set of skills. ``init_skills()`` is called once on startup;
``refresh_skills()`` rebuilds the registry on demand (e.g. after dropping new
files into ``./skills/``).
"""

from __future__ import annotations

import logging

from .config import get_settings
from .skills.loader import SkillLoader
from .skills.registry import SkillRegistry
from .skills.source import GitSource, LocalDirSource, SkillSource

logger = logging.getLogger(__name__)

_skill_registry: SkillRegistry | None = None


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
    _skill_registry = SkillRegistry(records)
    logger.info("loaded %d skills from %d sources", len(records), len(pairs))
    return len(records)


async def refresh_skills() -> int:
    return await init_skills()
