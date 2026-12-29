"""Shared horizon checks for bounded campaign decisions. No future enemy information."""

from typing import Any

from planning.campaign import prompt

# Leave room for builder travel, construction and a period of mining.
MIN_REMAINING = 165


def short_window(b: dict[str, Any]) -> bool:
    remaining = b.get("remaining")
    return remaining is not None and remaining < MIN_REMAINING and not b["second"]


def sustained_surplus(b: dict[str, Any]) -> bool:
    return bool(
        b["spare"]
        and b["expandable"]
        and not b["second"]
        and not short_window(b)
        and b.get("surplus_seconds", 0) >= 16
        and b["workers"] >= 19
        and b["marines"] + b["marauders"] >= 10
        and not b.get("pressure")
        and (b["minerals"] >= 750 or b.get("declining"))
    )


def skip_reason(b: dict[str, Any], cause: str = "") -> str | None:
    """Select the decision maker before spending a request. Never block a local review."""
    if not b.get("available"):
        return "unsafe"
    if cause == "upgrade":
        return "upgrade_local"
    if b["attack"] and b["armor"] and (b["second"] or not b["expandable"]):
        return "complete"
    if short_window(b):
        return "late"
    if b.get("pressure") or cause == "loss" and b["marines"] + b["marauders"] < 10:
        return "recover_local"
    if cause and (b["attack"] or b["armor"]) and (b["second"] or sustained_surplus(b)):
        return "settled"
    if cause == "interval" and b.get("plan") and b["researching"] and b["plan"]["economy"] == "EXPAND":
        return "executing"
    return None


def investment_prompt(b: dict[str, Any]) -> str:
    remaining = b.get("remaining")
    budget = f"剩{remaining}秒。" if remaining is not None else ""
    income = f"近45秒折合{b['rate']}矿/分" if b.get("rate") else "采矿速率未知"
    if b.get("declining"):
        income += "，较前段降逾两成"
    if b["second"]:
        outlook = "维持二矿补到32工，守矿会停补。"
    elif b["expandable"]:
        outlook = (f"可开矿已{b.get('surplus_seconds', 0)}秒。" if b["spare"] else "") + (
            "扩张是提前授权，条件满足才花400矿，约90秒后采矿补到32工。单矿久战会缺钱，安全时优先续产，受压先补兵。"
        )
    else:
        outlook = "目前不能新开矿。"
    context = (
        f"{budget}{income}。主力附近{b.get('formation', 0)}人，"
        f"{'正受压' if b.get('pressure') else '未见明显劣势'}。{outlook}"
    )
    description = prompt(b)
    if b.get("opening_risk"):
        description = description.replace("扩张等550矿6步兵", "275秒前扩张等650矿20步兵")
        context += (
            "高难虫族，约240秒可能遭遇首波，也可能和平发育。"
            "若重甲近家才从零转产，首个掠夺者常要再等45秒以上。"
            "提前混编会少产枪兵，评估遭突袭和对空的风险。"
        )
    return description.replace("只答一个字母。", context + "只答一个字母。")
