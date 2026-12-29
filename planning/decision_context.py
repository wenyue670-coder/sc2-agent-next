"""A minimal copy of the current P1 view. It exposes no executor or write path."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

MAX_WALL_SECONDS = 35.0
MAX_GAME_SECONDS = 45.0


class ContextError(ValueError):
    """A preview is no longer applicable to the observed session."""


@dataclass(frozen=True)
class DecisionContext:
    session: str
    version: int
    revision: int
    seq: int
    game_time: float
    facts: dict[str, Any]
    selection: tuple[str, ...]
    controls: tuple
    catalog: dict[str, dict[str, str]]

    @classmethod
    def capture(cls, state: dict[str, Any], selection: tuple[str, ...] = ()) -> DecisionContext:
        sid = state.get("session_id")
        sh = state.get("directive_shadow") or {}
        if not sid or state.get("source") in {"fake", "error"} or state.get("running") is False or state.get("result"):
            raise ContextError("当前没有可预览的对局。")
        if sh.get("session_id") != sid or sh.get("mode") != "shadow" or sh.get("fault") or sh.get("ended"):
            raise ContextError("本局的持续指挥记录不可用。")
        seq = state.get("seq")
        t = state.get("game_time")
        if (
            not isinstance(seq, int)
            or not isinstance(t, int | float)
            or not math.isfinite(t)
            or sh.get("seq") != seq
            or sh.get("game_time") != t
        ):
            raise ContextError("战况与指挥记录尚未同步。")
        own = {u["unit_ref"] for u in state.get("units", []) if u.get("owner") == 0 and u.get("unit_ref")}
        if len(set(selection)) != len(selection) or not set(selection) <= own:
            raise ContextError("选中的单位已变化，请重新选择。")
        facts = dict(
            current=sh.get("name", ""),
            plans=list(sh.get("plans", {})),
            roles=dict(sh.get("long", {})),
            human=sorted(sh.get("human", [])),
            alarm=bool(sh.get("crisis")),
            selected=len(selection),
        )
        if (opening := sh.get("opening")) and (
            opening.get("name") != facts["current"] or opening.get("plan") != facts["roles"]
        ):
            facts["opening"] = {"name": opening["name"], "plan": dict(opening["plan"])}
        if sh.get("paused"):
            facts["paused"] = sorted(sh["paused"])
        if sh.get("stop_attack"):
            facts["stopped"] = True
        if sh.get("live") != facts["roles"]:
            facts["duties"] = dict(sh.get("live", {}))
        controls = tuple(
            sorted(
                (k, tuple(v.get("assigned", [])), tuple(v.get("available", [])), v.get("blocked_by"))
                for k, v in sh.get("tasks", {}).items()
            )
        )
        catalog = {k: dict(v) for k, v in sh.get("plans", {}).items()}
        return cls(sid, sh["version"], state.get("control_revision", 0), seq, t, facts, selection, controls, catalog)

    def is_current(self, new: DecisionContext, age: float) -> bool:
        return (
            0 <= age < MAX_WALL_SECONDS
            and 0 <= new.game_time - self.game_time < MAX_GAME_SECONDS
            and new.seq >= self.seq
            and self.session == new.session
            and self.version == new.version
            and self.revision == new.revision
            and self.facts == new.facts
            and self.selection == new.selection
            and self.controls == new.controls
            and self.catalog == new.catalog
        )

    def model_input(self, say: str, draft: str = "", previous: tuple[str, ...] = ()) -> dict:
        # Deliberately omit raw player/unit identifiers, unrelated telemetry and session IDs.
        row = {"i": 1, "say": say, **self.facts}
        if previous:
            row["previous"] = list(previous[-2:])
        if draft:
            row["draft"] = draft
        return row
