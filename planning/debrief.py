"""Small observation log shared across frames, never replayed into the executor."""

from __future__ import annotations

from collections import deque
from typing import Any

from planning.mission import PRODUCTION, Step

ACTIVE = {"running", "waiting", "awaiting_signal"}


def as_step(row: dict[str, Any]) -> Step:
    return Step.model_validate({k: row[k] for k in ("action", "type_ref", "count") if k in row})


def retained(task: dict[str, Any]) -> list[Step]:
    """Carry a paid/pending production step and unresolved guards into the new tail."""
    if task["status"] not in ACTIVE:
        return []
    rows = task["steps"]
    i = task["index"]
    if rows[i].get("command_id"):
        keep = [as_step(rows[i])]
        i += 1
    else:
        keep = []
        start = i
        while start and rows[start - 1]["action"].startswith("wait_"):
            start -= 1
        keep.extend(as_step(row) for row in rows[start:i] if row["action"] != "wait_signal")
    while i < len(rows) and rows[i]["action"].startswith("wait_"):
        keep.append(as_step(rows[i]))
        i += 1
    if any(row["action"] == "wait_signal" for row in rows[i:]):
        keep.append(Step(action="wait_signal"))
    return keep


def supply_recovery(task: dict[str, Any]) -> list[Step]:
    """Insert exactly one supply order before a blocked guard or an unissued train."""
    rows = task["steps"][task["index"] :]
    if (
        task["status"] not in ACTIVE
        or rows[0]["action"] not in {"wait_supply", "train"}
        or rows[0].get("command_id")
        or any(row["action"] == "supply" for row in rows)
    ):
        return []
    # Preserve both past conditions (rechecked after supply) and future signal position.
    start = task["index"]
    while start and task["steps"][start - 1]["action"].startswith("wait_"):
        start -= 1
    prior = [as_step(row) for row in task["steps"][start : task["index"]] if row["action"] != "wait_signal"]
    actions = [Step(action="supply"), *prior, *(as_step(row) for row in rows)]
    return actions if len(actions) <= 8 else []


def advice(task: dict[str, Any] | None, basis: dict[str, Any]) -> dict[str, Any] | None:
    """Only propose. Even an urgent change needs a fresh, confirmed draft."""
    if not task or not basis:
        return None
    rows = task["steps"][task["index"] :]
    current = rows[0]
    pushing = any(s["action"] == "push" for s in rows)
    goal = ""
    if basis["threat"] and pushing:
        reason = "基地附近出现可见敌军，前压有风险。"
        if basis["marines"]:
            goal = "守家"
    elif basis["blocked"] and any(s["action"] in {"train", "wait_supply"} for s in rows):
        reason = "人口已满，后续训练可能卡住。"
        if basis["supply_possible"] and supply_recovery(task):
            goal = "补人口"
    elif pushing and basis["army_down"]:
        reason = "近期战斗单位净减少至少 3 个，请核对现有兵力。"
        if basis["marines"]:
            goal = "守家"
    elif current["action"] == "push" and task["status"] == "waiting":
        reason = task["message"]
        if basis["marines"]:
            goal = "守家"
    elif task["status"] == "waiting" and current["action"] not in PRODUCTION:
        reason = task["message"]
    else:
        return None
    note = (
        "保留在途生产和确认条件，预览改为守坡。"
        if goal == "守家"
        else ("预览在训练前补一次人口。" if goal else "请核对等待条件，指定新的后续目标。")
    )
    return {"reason": reason, "suggestion": note, "goal": goal}


class TacticalLog:
    def __init__(self) -> None:
        self.events: deque[dict[str, Any]] = deque(maxlen=32)
        self.serial = 0
        self.previous: dict[str, Any] = {}
        self.last_step: tuple[str, int] | None = None
        self.last_army: int | None = None
        self.contact_at = float("-inf")

    def observe(self, state: Any, facts: dict[str, Any], task: dict[str, Any] | None) -> list[dict[str, Any]]:
        me = state.players.get(0)
        if not me:
            return list(self.events)

        def emit(kind: str, detail: str) -> None:
            self.serial += 1
            self.events.append(
                {"id": self.serial, "at": round(state.game_time, 1), "kind": kind, "detail": detail[:220]}
            )

        def changed(key: str, value: Any) -> bool:
            old = self.previous.get(key)
            self.previous[key] = value
            return old != value

        army = facts["army"]
        if self.last_army is None:
            emit("start", f"开始记录，矿 {me.minerals}，气 {me.vespene}，战斗单位 {army}。")
            self.last_army = army
        elif abs(army - self.last_army) >= 3 or (army == 0 and self.last_army):
            emit("army", f"我方战斗单位从 {self.last_army} 变为 {army}，净变化 {army - self.last_army:+d}。")
            self.last_army = army
        near = facts.get("near_base")
        risk = None if near is None else bool(near)
        if changed("threat", risk) and (risk or self.serial > 1):
            emit(
                "base",
                f"基地附近看到 {near} 个敌方单位。"
                if risk
                else ("基地附近暂时看不到敌军，去向未知。" if near == 0 else "无法确认基地位置。"),
            )
        types = sorted(facts.get("enemy", {}))
        # A single engagement can flip visible types several times per second.
        # Keep the last published value so a persistent change survives throttling.
        if not types:
            self.previous["enemy"] = None
        elif state.game_time - self.contact_at >= 10 and changed("enemy", types):
            self.contact_at = state.game_time
            emit("contact", "当前可见敌军类型包括 " + "、".join(types[:5]) + "。")
        blocked = bool(me.supply_cap and me.supply_used >= me.supply_cap)
        if changed("supply", blocked or None):
            emit("supply", f"人口 {me.supply_used}/{me.supply_cap}，" + ("已满。" if blocked else "已有空位。"))
        tactics = facts["tactics"]
        if changed("tactics", tactics or None):
            emit(
                "tactic",
                "战术变化，"
                + "、".join(f"策略 {s['name']}，阶段 {s['stage']}，状态 {s['status']}" for s in tactics[:3])
                if tactics
                else "当前无挂载战术。",
            )
        if task:
            index = task["index"]
            key = (task["plan_id"], index)
            if self.last_step and self.last_step[0] == key[0] and self.last_step[1] < index:
                done = task["steps"][index - 1]
                emit("step", f"第 {index} 步 {done['label']}。{done['detail']}")
            if self.last_step and self.last_step[0] != key[0] and task.get("replaces"):
                emit("change", "玩家已确认新方案，后续步骤已替换，已提交的订单未重发。")
            self.last_step = key
            row = task["steps"][index]
            status = task["status"]
            message = task["message"]
            # Counters fluctuate every frame. Log transitions and receipts, not every tick.
            cause = message.split("，")[0] if status == "waiting" else status
            if row["action"].startswith("wait_") and status == "waiting":
                cause = "guard"
            if row["action"] == "push" and "运输机" in message:
                cause = "escort"
            if changed("step", (key, status, cause, row.get("submitted"), row.get("observed"))):
                label = {
                    "completed": "任务完成",
                    "cancelled": "撤销",
                    "expired": "超时",
                    "failed": "失败",
                    "interrupted": "中止",
                    "running": "检查中",
                    "waiting": "等待",
                    "awaiting_signal": "待确认",
                }.get(status, status)
                emit("mission", f"第 {index + 1} 步 {row['label']}。{label}。{message}")
        return list(self.events)


def directive_debrief(windows: deque, audit: deque, closed_count: int, audit_count: int, *, full: bool = False) -> dict:
    """Keep historical evidence immutable. A projection alone cannot prove execution."""
    from copy import deepcopy
    from itertools import islice

    def tail(records: deque) -> list:
        return deepcopy(list(records) if full else list(reversed(list(islice(reversed(records), 4)))))

    return dict(
        closed_count=closed_count,
        closed=tail(windows),
        closed_evicted=closed_count - len(windows),
        event_count=audit_count,
        events=tail(audit),
        events_evicted=audit_count - len(audit),
    )
