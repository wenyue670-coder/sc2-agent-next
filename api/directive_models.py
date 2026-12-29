"""Strict preview inputs, transient review state and user-visible effects."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from agent.directive_parser import ACTIONS
from agent.local_preview import Route
from agent.preview_revision import Review
from agent.task_router import Plan
from planning.decision_context import DecisionContext


class PreviewInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=512)
    turn: int = Field(gt=0, le=2**53 - 1)
    draft_id: str | None = Field(default=None, min_length=1, max_length=64)
    selected: list[str] = Field(default_factory=list, max_length=128)


class CheckInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    draft_id: str = Field(min_length=1, max_length=64)
    turn: int = Field(gt=0, le=2**53 - 1)
    selected: list[str] = Field(default_factory=list, max_length=128)


class ConfirmInput(CheckInput):
    """Only an opaque reference. Operations and player text stay on the server."""


class DiscardInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    turn: int = Field(gt=0, le=2**53 - 1)


class PollInput(DiscardInput):
    ticket: str = Field(min_length=32, max_length=32)


@dataclass
class Entry:
    request: PreviewInput
    basis: DecisionContext
    start: float
    previous: tuple[str, ...] = ()
    result: dict | None = None
    ticket: str = ""
    route: Route | None = None
    decision: Plan | None = None
    verification: str = ""
    review: Review | None = None
    parts: tuple = ()
    held: tuple = ()
    interim: dict | None = None


def describe_effects(context: DecisionContext, view: dict) -> list[str]:
    """Compare trusted P1 assignments locally. Raw team membership stays off the model prompt."""
    if view["status"] not in {"review", "scheduled_preview"}:
        return []
    old = context.facts["roles"]
    projected = dict(old)
    scope = []
    result = []
    for op in view["operations"]:
        kind = op[0]
        if kind in {"run", "later"}:
            projected = context.catalog[op[1]]
            scope = [k for k in dict.fromkeys([*old, *projected]) if old.get(k) != projected.get(k)]
            view["scope"] = scope
            view["preserve"] = [k for k in old if k not in scope]
        elif kind in {"edit", "cancel"}:
            scope.append(op[1])
            if kind == "edit":
                projected[op[1]] = op[2]
            else:
                projected.pop(op[1], None)
        elif kind == "temp":
            result.append(f"{op[1]}　期限结束后重新核对原任务「{ACTIONS[old[op[1]]]}」")
        elif kind in {"take", "give", "pause", "resume"}:
            if op[1] in old:
                result.append(f"{op[1]}　长期目标仍为「{ACTIONS[old[op[1]]]}」")
            elif op[1] == "选中":
                result.append("未选中的单位保留原控制权")
        elif kind == "undo":
            result.append("只核对撤回意图，未恢复历史版本")
    for team in scope:
        before = ACTIONS.get(old.get(team, ""), "无分工")
        after = ACTIONS.get(projected.get(team, ""), "无分工")
        result.append(f"{team}　{before} → {after}")
        if team in context.facts["human"]:
            result.append(f"{team}　玩家接管继续有效")
    return result
