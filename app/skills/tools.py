"""Tools the agent uses to discover and load skills.

These are registered globally in the same ``@tool`` registry as ``shell`` /
``fs`` / ``http_fetch``. They read the active :class:`SkillRegistry` from a
:class:`~contextvars.ContextVar` bound by the current agent run.
"""

from __future__ import annotations

import asyncio

from ..tools.registry import ToolError, tool
from .registry import current_skill_registry

_MAX_OUTPUT = 64 * 1024


@tool
def list_skills(query: str = "", limit: int = 20) -> list[dict]:
    """Search available skills by name or description.

    Returns a list of ``{name, description, source, trusted, allowed_tools}``.
    """
    reg = current_skill_registry()
    if reg is None:
        return []
    return [r.to_summary() | {"description": r.description} for r in reg.search(query, limit)]


@tool
def load_skill(name: str) -> dict:
    """Load a skill's full body and metadata.

    Call this BEFORE acting on a task that matches a skill's description.
    Returns ``{name, body, root, allowed_tools, trusted, source}``. Use
    ``fs_read``/``fs_list`` with paths joined under ``root`` to access any
    files the skill references.
    """
    reg = current_skill_registry()
    if reg is None:
        raise ToolError("skill registry not bound to this run")
    rec = reg.get(name)
    if rec is None:
        raise ToolError(f"unknown skill: {name}")
    body = rec.load_body()
    if len(body) > _MAX_OUTPUT:
        body = body[:_MAX_OUTPUT] + "\n... [truncated]"
    reg.mark_loaded(rec)
    return {
        "name": rec.name,
        "body": body,
        "root": str(rec.root),
        "allowed_tools": rec.allowed_tools,
        "trusted": rec.trusted,
        "source": rec.source,
    }


@tool
async def run_skill_script(skill: str, script: str, args: list[str] | None = None) -> str:
    """Run a script that lives inside a skill's directory.

    ``script`` is resolved relative to the skill's root and MUST stay inside it.
    Only skills under SKILLS_TRUSTED_PATHS may use this tool.
    """
    reg = current_skill_registry()
    if reg is None:
        raise ToolError("skill registry not bound to this run")
    rec = reg.get(skill)
    if rec is None:
        raise ToolError(f"unknown skill: {skill}")
    if not rec.trusted:
        raise ToolError(
            f"skill {skill} is not in a trusted path; run_skill_script is forbidden"
        )

    target = (rec.root / script).resolve()
    try:
        target.relative_to(rec.root)
    except ValueError as exc:
        raise ToolError("script path escapes skill root") from exc
    if not target.is_file():
        raise ToolError(f"script not found: {target}")

    cmd: list[str] = []
    if target.suffix == ".py":
        cmd = ["python3", str(target), *(args or [])]
    elif target.suffix in {".sh", ""} or target.stat().st_mode & 0o111:
        cmd = [str(target), *(args or [])]
    else:
        raise ToolError(f"don't know how to execute {target.name}")

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(rec.root),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=120)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise ToolError("skill script timed out after 120s") from exc

    text = out.decode("utf-8", errors="replace")
    if len(text) > _MAX_OUTPUT:
        text = text[:_MAX_OUTPUT] + "\n... [truncated]"
    return f"exit_code={proc.returncode}\n{text}"


__all__: list[str] = []  # tools register via @tool side-effects
_ = (list_skills, load_skill, run_skill_script)  # silence linters
