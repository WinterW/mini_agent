"""Agent loop: provider-agnostic, tool-using, streaming."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from ..tools import REGISTRY, ToolError, visible_specs
from ..tools.registry import ToolRegistry
from .messages import Event, Message, ToolCall
from .prompts import DEFAULT_SYSTEM_PROMPT, render_skills_block

if TYPE_CHECKING:
    from ..providers.base import LLMProvider
    from ..skills.registry import SkillRegistry

logger = logging.getLogger(__name__)


class Agent:
    """Multi-turn ReAct-style agent.

    The loop:

    1. Append the user message.
    2. Stream a model response, collecting text deltas and tool-call requests.
    3. If no tool calls, emit ``done`` and stop.
    4. Otherwise invoke each tool, append a ``tool`` message with the result,
       and go back to step 2.
    5. Stop after ``max_steps`` iterations and emit ``error``.

    The Agent itself is provider-agnostic; it never imports an LLM SDK.
    """

    def __init__(
        self,
        provider: LLMProvider,
        tool_registry: ToolRegistry = REGISTRY,
        skill_registry: SkillRegistry | None = None,
        system_prompt: str = "",
        max_steps: int = 10,
        tool_timeout: float = 60.0,
        skill_index_limit: int = 80,
        skill_preload: list[str] | None = None,
        history: list[Message] | None = None,
    ) -> None:
        self.provider = provider
        self.tools = tool_registry
        self.skills = skill_registry
        self.max_steps = max_steps
        self.tool_timeout = tool_timeout
        self.skill_index_limit = skill_index_limit

        sys_text = (system_prompt or DEFAULT_SYSTEM_PROMPT).strip()
        if self.skills is not None:
            sys_text += "\n" + render_skills_block(
                self.skills.summarise(), self.skill_index_limit
            )
            preload_block = _render_preloaded_skills(self.skills, skill_preload or [])
            if preload_block:
                sys_text += "\n" + preload_block
        self.messages: list[Message] = [Message("system", sys_text.strip())]
        if history:
            self.messages.extend(history)

    def _current_tool_schemas(self) -> list[dict]:
        """Compute the tool list for the current turn.

        If a skill was loaded with an ``allowed-tools`` whitelist, intersect
        the registry with that whitelist so the model can't reach for tools
        the skill explicitly forbade.
        """
        allow: set[str] | None = None
        if self.skills is not None:
            active_allow = self.skills.active_allowed_tools()
            if active_allow is not None:
                allow = set(active_allow)
        if self.tools is REGISTRY:
            schemas = [
                t.to_openai_schema()
                for t in visible_specs()
                if allow is None or t.name in allow
            ]
            return schemas
        return self.tools.to_openai_schemas(allow=allow)

    async def run(self, user_input: str | None = None) -> AsyncIterator[Event]:
        if user_input is not None:
            self.messages.append(Message("user", user_input))

        for step in range(self.max_steps):
            yield Event("step", {"index": step})

            text_buf: list[str] = []
            pending_calls: list[ToolCall] = []
            errored = False

            async for ev in self.provider.stream(
                list(self.messages), self._current_tool_schemas()
            ):
                if ev.type == "token":
                    text_buf.append(ev.data.get("text", ""))
                    yield ev
                elif ev.type == "tool_call":
                    assert isinstance(ev.data, ToolCall)
                    pending_calls.append(ev.data)
                    yield ev
                elif ev.type == "error":
                    errored = True
                    yield ev
                    break
                elif ev.type == "done":
                    break
                else:
                    yield ev

            if errored:
                return

            assistant_text = "".join(text_buf)
            self.messages.append(
                Message("assistant", assistant_text, tool_calls=list(pending_calls))
            )

            if not pending_calls:
                yield Event("done", None)
                return

            for tc in pending_calls:
                try:
                    result = await self.tools.invoke(
                        tc.name,
                        tc.arguments,
                        timeout=self.tool_timeout,
                    )
                    result_text = _stringify(result)
                except ToolError as exc:
                    result_text = f"ERROR: {exc}"
                except Exception as exc:  # noqa: BLE001
                    logger.exception("Unexpected tool error")
                    result_text = f"ERROR: unexpected {type(exc).__name__}: {exc}"

                self.messages.append(
                    Message("tool", result_text, tool_call_id=tc.id, name=tc.name)
                )
                yield Event(
                    "tool_result",
                    {"id": tc.id, "name": tc.name, "result": result_text},
                )

                if tc.name == "load_skill" and self.skills is not None:
                    info = self.skills.last_loaded_summary()
                    if info is not None:
                        yield Event("skill_loaded", info)
                if tc.name == "run_skill_script":
                    yield Event(
                        "skill_script_executed",
                        {"args": tc.arguments, "result_len": len(result_text)},
                    )

        yield Event("error", "max_steps exceeded")


def _stringify(value: object) -> str:
    """Render a tool's return value for inclusion in a tool message."""
    if isinstance(value, str):
        return value
    try:
        import json

        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:  # noqa: BLE001
        return str(value)


def _render_preloaded_skills(skill_registry: SkillRegistry, names: list[str]) -> str:
    blocks: list[str] = []
    for name in names:
        rec = skill_registry.get(name)
        if rec is None:
            logger.warning("SKILLS_PRELOAD requested unknown skill: %s", name)
            continue
        body = rec.load_body()
        blocks.append(f"## {rec.name}\n{body}")
    if not blocks:
        return ""
    return "\nPRELOADED SKILLS\n" + "\n\n".join(blocks)
