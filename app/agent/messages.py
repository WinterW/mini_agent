"""Unified message and event model.

This is the only language spoken between the Agent loop and any LLM provider.
Providers MUST translate from/to this model in their adapters; the rest of the
codebase MUST NOT import LLM SDKs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Role = Literal["system", "user", "assistant", "tool"]
EventType = Literal[
    "session",
    "token",
    "tool_call",
    "tool_result",
    "skill_loaded",
    "skill_script_executed",
    "step",
    "done",
    "error",
]


@dataclass
class ToolCall:
    """A model-issued request to invoke a tool."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Message:
    """A turn in the conversation, normalised across providers."""

    role: Role
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            out["tool_calls"] = [tc.to_dict() for tc in self.tool_calls]
        if self.tool_call_id is not None:
            out["tool_call_id"] = self.tool_call_id
        if self.name is not None:
            out["name"] = self.name
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Message:
        tool_calls_raw = data.get("tool_calls") or []
        tool_calls = [
            ToolCall(
                id=tc.get("id", ""),
                name=tc["name"],
                arguments=tc.get("arguments") or {},
            )
            for tc in tool_calls_raw
        ]
        return cls(
            role=data["role"],
            content=data.get("content") or "",
            tool_calls=tool_calls,
            tool_call_id=data.get("tool_call_id"),
            name=data.get("name"),
        )


@dataclass
class Event:
    """A streaming event emitted by the agent loop.

    Types:
        session               - session metadata for an orchestrated run
        token                 - text delta from the assistant
        tool_call             - the model wants to invoke a tool (full ToolCall)
        tool_result           - a tool finished executing
        skill_loaded          - a skill body was loaded into context (audit)
        skill_script_executed - a skill-bundled script was run (audit)
        step                  - new agent loop iteration started
        done                  - the run completed successfully
        error                 - the run aborted with an error
    """

    type: EventType
    data: Any = None

    def to_dict(self) -> dict[str, Any]:
        if isinstance(self.data, ToolCall):
            payload: Any = self.data.to_dict()
        else:
            payload = self.data
        return {"type": self.type, "data": payload}
