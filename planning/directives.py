"""Structured inputs for P1. No text parsing, network access or game actions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Action = Literal["家", "工", "矿", "探", "压", "停", "采", "产"]
CATEGORY = {
    "家": "defense",
    "工": "defense",
    "矿": "defense",
    "探": "scouting",
    "压": "pressure",
    "停": "hold",
    "采": "economy",
    "产": "economy",
}
COMBAT = frozenset({"家", "工", "矿", "压"})
# Each command admits only the named required and optional fields.
SHAPES = {
    "open": ("name plan", "text wait_signal low_loss"),
    "save": ("name plan", "text"),
    "drop": ("name", ""),
    "run": ("name", ""),
    "edit": ("team action", "text"),
    "undo": ("", ""),
    "abort": ("", "name"),
    "query": ("", "name"),
    "start": ("", "episode scope"),
    "temp": ("team action", "episode"),
    "clear": ("", "episode"),
    "insert": ("team action until", ""),
    "finish": ("team ticket", ""),
    "take": ("team", ""),
    "give": ("team", ""),
    "pause": ("team", ""),
    "resume": ("team", ""),
    "cancel": ("", "team"),
    "bind": ("team refs", ""),
    "rebase": ("site", ""),
    "resume_attack": ("", ""),
}


class Directive(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    cmd: Key
    wait_signal: bool = False
    low_loss: bool = False
    name: Key | None = None
    plan: dict[Key, Action] | None = Field(default=None, min_length=1, max_length=16)
    text: str | None = Field(default=None, min_length=1, max_length=512)
    team: Key | None = None
    action: Action | None = None
    episode: Key = "alarm"
    scope: list[Key] | None = Field(default=None, min_length=1, max_length=16)
    until: float | None = Field(default=None, ge=0)
    ticket: Key | None = None
    refs: list[Key] | None = Field(default=None, min_length=1, max_length=128)
    site: Key | None = None

    @model_validator(mode="after")
    def check_shape(self) -> Self:
        if self.cmd not in SHAPES or self.episode == "@tactical":
            raise ValueError("unsupported operation")
        required, optional = (set(x.split()) for x in SHAPES[self.cmd])
        actual = self.model_fields_set - {"cmd"}
        if not required <= actual <= required | optional or any(getattr(self, k) is None for k in actual):
            raise ValueError("invalid fields")
        for seq in (self.refs, self.scope):
            if seq and len(set(seq)) != len(seq):
                raise ValueError("duplicate unit or team")
        return self


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    session_id: Key
    event_id: Key
    basis: int = Field(ge=0)
    confirmed: bool = False
    source: Literal["player", "observation", "candidate"] = "player"
    payload: Directive


@dataclass(frozen=True)
class Goal:
    name: str = ""
    plan: dict[str, str] = field(default_factory=dict)
    text: str = ""


@dataclass
class Alarm:
    scope: frozenset[str] | None
    orders: dict[str, str] = field(default_factory=dict)

    def affects(self, team: str, action: str, *, tactical: bool) -> bool:
        if tactical:
            return action in COMBAT
        return self.scope is None or team in self.scope
