"""Skill sources: where SKILL.md files come from.

Three implementations:

- :class:`LocalDirSource` — scans an existing directory.
- :class:`GitSource` — shallow-clones (or pulls) a git repo on demand.
- :class:`HttpSource` — fetches a JSON index from a URL and lazy-fetches
  individual SKILL.md files (intended for lightweight private markets).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Protocol, runtime_checkable

import httpx

logger = logging.getLogger(__name__)

DEFAULT_CACHE = Path(
    os.environ.get("MINI_AGENT_CACHE")
    or (Path.home() / ".cache" / "mini-agent")
).expanduser()


@runtime_checkable
class SkillSource(Protocol):
    """Skill source protocol.

    ``id`` is a stable, human-readable identifier used for audit logs.
    ``sync()`` is idempotent and returns a local directory ready to scan.
    """

    id: str

    async def sync(self) -> Path: ...


class LocalDirSource:
    def __init__(self, path: Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.id = f"local:{self.path}"

    async def sync(self) -> Path:
        return self.path


class GitSource:
    def __init__(
        self,
        url: str,
        ref: str | None = None,
        cache_dir: Path = DEFAULT_CACHE,
    ) -> None:
        self.url = url
        self.ref = ref
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
        self.path = cache_dir / "skills" / digest
        self.id = f"git:{url}"

    async def sync(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            cmd = ["git", "clone", "--depth", "1"]
            if self.ref:
                cmd += ["--branch", self.ref]
            cmd += [self.url, str(self.path)]
            await _run(cmd)
        else:
            await _run(["git", "-C", str(self.path), "fetch", "--depth", "1", "origin"])
            await _run(["git", "-C", str(self.path), "reset", "--hard", "FETCH_HEAD"])
        return self.path


class HttpSource:
    """Fetches an index JSON describing remote SKILL.md URLs.

    Index format (minimal)::

        {
          "skills": [
            {"name": "foo", "url": "https://.../foo/SKILL.md", "description": "..."}
          ]
        }
    """

    def __init__(self, index_url: str, cache_dir: Path = DEFAULT_CACHE) -> None:
        self.index_url = index_url
        digest = hashlib.sha256(index_url.encode("utf-8")).hexdigest()[:12]
        self.path = cache_dir / "skills-http" / digest
        self.id = f"http:{index_url}"

    async def sync(self) -> Path:
        self.path.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(self.index_url)
            resp.raise_for_status()
            data = resp.json()
            for entry in data.get("skills", []):
                name = entry["name"]
                url = entry["url"]
                target_dir = self.path / name
                target_dir.mkdir(parents=True, exist_ok=True)
                target = target_dir / "SKILL.md"
                if target.exists():
                    continue
                r = await client.get(url)
                r.raise_for_status()
                target.write_text(r.text, encoding="utf-8")
            (self.path / "_index.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return self.path


async def _run(cmd: list[str]) -> None:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(
            f"command {cmd!r} failed with code {proc.returncode}: "
            f"{out.decode('utf-8', errors='replace')}"
        )
