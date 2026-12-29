"""Shared economic review triggers and local vetoes, independent of the model provider."""

from typing import Any

from planning.campaign import options, recommend
from planning.horizon import short_window, skip_reason, sustained_surplus

REASONS = {
    "late": "对局剩余时间较短，优先保障当下兵力。",
    "surplus": "单矿持续有安全余量，启动二矿投资。",
    "recover_local": "前线恢复期间就地评估。",
    "rules": "按本地规则选择。",
    "model": "模型选择通过现场复核。",
    "rebuild": "前线吃紧，先恢复兵力。",
    "workers": "二矿尚未补足工人，继续经营矿线。",
    "upgrade": "跳过已完成的科技，补齐另一项升级。",
    "commit": "保留刚启动的投资，不在短时间内反复转向。",
    "complete": "两项升级均已完成，后续运营由本地接管。",
    "empty": "模型没有返回选择，使用本地方案。",
    "invalid": "选项无效，使用本地方案。",
    "timeout": "回复已过期，重新按本地情况评估。",
    "change": "现场条件已变化，使用最新本地方案。",
    "offline": "模型不可用，使用本地方案。",
}


def needs_model(b: dict[str, Any]) -> bool:
    return skip_reason(b) is None


def resolve(b: dict[str, Any], proposal: tuple[str, ...] | None, source: str) -> tuple[tuple[str, ...], str]:
    """Never synthesize an unoffered option. Recheck against the latest board."""
    rule = recommend(b)
    choice = proposal or rule
    plan = b.get("plan")
    if choice == ("KEEP",):
        if not plan:
            choice, source = rule, "invalid"
        else:
            choice = (plan["route"], plan["economy"], rule[2])
    route, eco, signal = choice
    tech, economy = options(b)
    if route not in tech or eco not in economy:
        route, eco, signal = rule
        source = "change"
    if (
        eco == "EXPAND"
        and not b["second"]
        and (b["losses"] or b.get("pressure"))
        and b["marines"] + b["marauders"] < 10
        and b["minerals"] < 800
    ):
        eco, source = "HOLD", "rebuild"
    if eco == "HOLD" and b["second"] and b["expandable"] and b["workers"] < 25 and b["minerals"] >= 450:
        eco, source = "EXPAND", "workers"
    if eco == "EXPAND" and short_window(b):
        eco, source = "HOLD", "late"
    elif eco == "HOLD" and sustained_surplus(b):
        eco, source = "EXPAND", "surplus"
    done = b["armor"] if route == "PLATING" else b["attack"]
    if (
        done
        and not (b["attack"] and b["armor"])
        and not b["researching"]
        and not (route == "PIERCE" and b["counter"] == "HEAVY" and b["marauders"] < 3)
    ):
        route, source = rule[0], "upgrade"
    if (
        plan
        and b["now"] - plan["since"] < 45
        and route != plan["route"]
        and b["counter"] == "UNKNOWN"
        and b.get("researching")
    ):
        route, source = plan["route"], "commit"
    return (route, eco, signal), source


def trigger(b: dict[str, Any], prev: dict[str, Any]) -> str | None:
    """One review per meaningful change, with a quiet interval after a decision."""
    if not b.get("available") or b["now"] < (90 if b.get("opening_risk") else 120):
        return None
    if not prev:
        return "opening"
    age = b["now"] - prev["now"]
    if age < 55:
        return None
    plan = b.get("plan")
    if not plan:
        return "renew"
    if b.get("pressure") and not prev.get("pressure"):
        return "pressure"
    if b["losses"] > prev["losses"]:
        return "loss"
    if b["counter"] != "UNKNOWN" and b["counter"] != prev["counter"]:
        return "contact"
    if (b["attack"], b["armor"]) != (prev["attack"], prev["armor"]):
        return "upgrade"
    if short_window(b) and plan["economy"] == "EXPAND":
        return "deadline"
    if sustained_surplus(b) and plan["economy"] == "HOLD":
        return "surplus"
    if not short_window(b) and b["spare"] and plan["economy"] == "HOLD" and b["minerals"] >= 700 and not prev["spare"]:
        return "expansion"
    if age >= 135:
        return "interval"
    return None
