"""Default system prompts."""

from __future__ import annotations

DEFAULT_SYSTEM_PROMPT = """\
You are a helpful general-purpose AI assistant with access to a small set of tools
(shell, fs, http_fetch) and, optionally, a library of pre-authored "skills".

Guidelines:
- Prefer reading and reasoning over speculative tool use.
- When the user's task plausibly matches a known skill (see SKILLS section below
  if present), call `load_skill(name)` to read its full instructions BEFORE acting.
- Keep tool arguments minimal and JSON-serializable.
- After all required tool calls, give the user a concise final answer.
"""


def render_skills_block(skills: list[dict], limit: int) -> str:
    """Render a name+description index for the system prompt."""
    if not skills:
        return ""
    truncated = skills[:limit]
    lines = [
        "",
        "SKILLS — bundled instructions you can load on demand.",
        "Call `load_skill(name)` to read the full body of a relevant skill.",
        "Do not load skills speculatively.",
        "",
        "Available skills:",
    ]
    for s in truncated:
        desc = (s.get("description") or "").strip().replace("\n", " ")
        if len(desc) > 240:
            desc = desc[:237] + "..."
        lines.append(f"- {s['name']}: {desc}")
    if len(skills) > limit:
        lines.append(
            f"... ({len(skills) - limit} more, use `list_skills(query=...)` to search)"
        )
    return "\n".join(lines)
