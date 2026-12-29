"""Policy choices are bounded predicates for a future fight. No raw targets are accepted."""

from typing import Any

MODES = {
    "K": "近战过半或有爆虫就拉开，远程混编优先集火",
    "F": "保持火力，先点杀爆虫和高伤目标，濒危近身才退",
    "L": "初见敌群不全或吃亏先靠拢友军，有爆虫时拉开，队形完整后集火",
}


def branch(mode: str, contact: dict[str, Any]) -> str:
    if mode in {"L", "K"} and contact.get("explosive"):
        return "K"
    if mode == "L" and (contact.get("uncertain") or contact["outlook"] == "risk"):
        return "L"
    if mode == "K" and contact["melee"] * 2 >= contact["foes"]:
        return "K"
    return "F"


DURATION = 165
MAX_AGE = 40


def recommend(b: dict[str, Any]) -> str:
    if b["counter"] == "LIGHT" or "baneling" in b.get("species", ()):
        return "K"
    if b["counter"] in {"HEAVY", "AIR"}:
        return "F"
    if b.get("losses") or b.get("formation", 0) < (b["marines"] + b["marauders"]) * 0.55:
        return "L"
    return "F"


def prompt(b: dict[str, Any]) -> str:
    contact = b.get("exchange") or {}
    history = b.get("last_fight") or {}
    sight = " ".join(f"{k}最多{v['count']}最近{v['age']}秒前" for k, v in b["sightings"].items()) or "未见分类兵种"
    condition = (
        f"可见交战6秒预计我损{contact['own_loss']:.0%}敌损{contact['enemy_loss']:.0%}" if contact else "尚无明确交火"
    )
    prior = f"前次接触预估损失{history['expected']:.0%}，6秒后实损{history['actual']:.0%}。" if history else ""
    if contact.get("uncertain"):
        condition = "初见敌军不全或有特殊单位，无法判断优势"
    tech = "、".join(b.get("species", ())) or "未知"
    return (
        f"SC2人族未来{DURATION}秒条件预案。第{int(b['now'])}秒，枪兵{b['marines']}掠夺者{b['marauders']}，"
        f"主力附近{b.get('formation', 0)}人，攻防{b['attack']}/{b['armor']}，曾重损{b['losses']}波。"
        f"近75秒{sight}，见过{tech}。{condition}。{prior}回防和撤退优先，不追入迷雾。"
        "迟疑会让虫族积累科技。阵型完整且火力足时争取速决，敌近战多时优先保持距离，容易脱节时稳阵。"
        "选最合适的一项，只答一个字母。" + " ".join(k + v for k, v in MODES.items())
    )


def rejection(state: dict[str, Any], draft: dict[str, Any]) -> str | None:
    from . import combined

    b = state.get("campaign") or {}
    if state.get("result") or state.get("running") is False or state.get("session_id") != draft["session_id"]:
        return "session"
    if state.get("control_revision") != draft["revision"]:
        return "control"
    if not b.get("available"):
        return "unsafe"
    if b["identity"] != draft["identity"] or b["generation"] != draft["generation"]:
        return "generation"
    if not 0 <= b["now"] - draft["at"] <= MAX_AGE:
        return "expired"
    if b["counter"] != draft["counter"]:
        return "enemy_change"
    if draft.get("route"):
        if draft["route"] not in combined.ROUTES or draft.get("source") not in (
            "rules",
            "model",
            "offline",
            "invalid",
            "steady",
        ):
            return "invalid"
        if b.get("arsenal", {}).get("detection") != draft.get("detection"):
            return "detection"
        if draft.get("intel") and not set(draft["intel"]).intersection(b.get("species", ())):
            return "lost_intel"
    return None if draft["policy"] in MODES else "invalid"


def valid(state: dict[str, Any], draft: dict[str, Any]) -> bool:
    return rejection(state, draft) is None
