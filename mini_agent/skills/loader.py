"""Discover SKILL.md files and parse their YAML frontmatter."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from .registry import SkillRecord

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
_MAX_DEPTH = 6


def parse_skill_md(text: str) -> tuple[dict[str, Any], str]:
    """Parse a SKILL.md document.

    Returns ``(frontmatter, body)``. If no frontmatter is present, returns an
    empty dict and the original text as body.
    """
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    raw_fm, body = m.group(1), m.group(2)
    try:
        fm = yaml.safe_load(raw_fm) or {}
    except yaml.YAMLError as exc:
        logger.warning("Bad YAML frontmatter: %s", exc)
        fm = {}
    if not isinstance(fm, dict):
        fm = {}
    return fm, body


def _coerce_field(fm: dict[str, Any], *keys: str) -> Any:
    """Read the first present key from ``fm`` (tolerant to alias spellings)."""
    for k in keys:
        if k in fm and fm[k] not in (None, ""):
            return fm[k]
    return None


def _normalise_allowed_tools(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return [s.strip() for s in re.split(r"[,\s]+", value) if s.strip()]
    if isinstance(value, list):
        return [str(s).strip() for s in value if str(s).strip()]
    return None


def _build_record(
    skill_md: Path,
    source_id: str,
    source_root: Path,
    trusted_roots: list[Path],
) -> SkillRecord | None:
    try:
        text = skill_md.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("Cannot read %s: %s", skill_md, exc)
        return None
    fm, _ = parse_skill_md(text)

    description = _coerce_field(fm, "description", "desc") or ""
    name = _coerce_field(fm, "name") or _derive_name(skill_md, source_root)

    if not description:
        # Skills without a description are useless to the model; skip them.
        logger.debug("Skipping %s: missing description", skill_md)
        return None

    trusted = any(_is_under(skill_md.parent, root) for root in trusted_roots)

    return SkillRecord(
        name=str(name),
        description=str(description),
        full_path=skill_md.resolve(),
        root=skill_md.parent.resolve(),
        source=source_id,
        frontmatter=fm,
        allowed_tools=_normalise_allowed_tools(
            _coerce_field(fm, "allowed-tools", "allowed_tools")
        ),
        trusted=trusted,
    )


def _derive_name(skill_md: Path, source_root: Path) -> str:
    """Derive a stable name when frontmatter lacks one."""
    try:
        rel = skill_md.parent.relative_to(source_root)
    except ValueError:
        rel = skill_md.parent
    parts = [p for p in rel.parts if p not in (".",)]
    return "/".join(parts) or skill_md.parent.name


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _walk_skills(root: Path, max_depth: int = _MAX_DEPTH) -> list[Path]:
    """Yield SKILL.md paths beneath ``root`` while skipping common noise."""
    if not root.exists() or not root.is_dir():
        return []

    found: list[Path] = []
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}

    def _walk(d: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = list(d.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                if entry.name in skip_dirs or entry.name.startswith("."):
                    if entry.name not in {".prompts"}:
                        continue
                _walk(entry, depth + 1)
            elif entry.is_file() and entry.name == "SKILL.md":
                found.append(entry)

    _walk(root, 0)
    return found


class SkillLoader:
    """Scan a list of skill source roots and produce :class:`SkillRecord`s."""

    def __init__(self, trusted_roots: list[Path] | None = None) -> None:
        self.trusted_roots: list[Path] = trusted_roots or []

    def load_from_paths(
        self, sources: list[tuple[str, Path]]
    ) -> list[SkillRecord]:
        """Scan multiple ``(source_id, root)`` pairs and return all records.

        Earlier entries take precedence on name collision.
        """
        out: list[SkillRecord] = []
        seen: set[str] = set()
        for source_id, root in sources:
            for skill_md in _walk_skills(root):
                rec = _build_record(skill_md, source_id, root, self.trusted_roots)
                if rec is None:
                    continue
                if rec.name in seen:
                    logger.info(
                        "Skill name collision: %s (kept earlier from %s, ignored %s)",
                        rec.name,
                        next(r for r in out if r.name == rec.name).source,
                        rec.source,
                    )
                    continue
                seen.add(rec.name)
                out.append(rec)
        return out
