"""Skills subsystem.

Consumes the de-facto SKILL.md format used by Claude Code, Cursor, and Codex:

- A skill is a directory containing a ``SKILL.md`` file.
- ``SKILL.md`` starts with YAML frontmatter (``name``, ``description``, ...).
- The body is markdown instructions for the LLM.

We discover, index, and lazily load skills, then expose three tools to the
model: ``list_skills``, ``load_skill``, ``run_skill_script``.
"""

from . import tools  # noqa: F401  (side-effect: register skill tools)
from .loader import SkillLoader
from .registry import SkillRecord, SkillRegistry, bind_skill_registry, current_skill_registry
from .source import GitSource, HttpSource, LocalDirSource, SkillSource

__all__ = [
    "GitSource",
    "HttpSource",
    "LocalDirSource",
    "SkillLoader",
    "SkillRecord",
    "SkillRegistry",
    "SkillSource",
    "bind_skill_registry",
    "current_skill_registry",
]
