"""Bounded Terran production choices. Neither map nor opponent identity is a feature."""

from typing import Any

from .contingency import MODES

CLASSIFIER = "SC2即时分类，限时，按兵种匹配。路线 T攻城压制重装或群伤 M医疗机动 B均衡 A对空。战术 K拉扯 F集火 L稳阵。防空须有空袭证据，重装或群伤压境且坦克少时优先T。只给路线和战术各一字母，中间空格。"
ROUTES = {
    "T": "攻城火力，先坦克再医疗，增加装甲前排",
    "M": "机动续航，先医疗和步兵科技，少量坦克",
    "B": "均衡混编，坦克医疗交替，保持步兵升级",
    "A": "防空，保留更多陆战队员和医疗，压低地面重装比例",
}
SPECIAL = {"lurker", "lurker_burrowed", "banshee", "dark_templar", "widow_mine", "widowmineburrowed", "ghost"}
DURATION = 205


def recommend(b: dict[str, Any]) -> str:
    seen = set(b.get("species", ()))
    if b["counter"] == "AIR":
        return "A"
    if (
        seen.intersection(
            {
                "baneling",
                "lurker",
                "lurker_burrowed",
                "colossus",
                "disruptor",
                "high_templar",
                "siege_tank_sieged",
                "ravager",
                "infestor",
            }
        )
        or b["counter"] == "HEAVY"
    ):
        return "T"
    if b["counter"] == "LIGHT" or b.get("losses"):
        return "M"
    return "B"


def goals(route: str, infantry: int, bases: int, counter: str) -> dict[str, int]:
    scale = max(1, min(4, 1 + infantry // 18, 2 if bases < 2 else 4))
    tank, med, fraction = {
        "B": (scale + 1, scale + 1, 0.20),
        "M": (max(1, scale - 1), scale + 2, 0.14),
        "T": (2 * scale, max(1, scale), 0.27),
        "A": (0, scale + 1, 0.06),
    }[route]
    if counter != "AIR" and infantry >= 20:
        tank = max(tank, 3 if infantry >= 40 and bases >= 2 else 2)
    if counter == "AIR":
        tank, fraction = min(tank, 1), min(fraction, 0.1)
    return dict(tank=tank, med=med, marauder=min(20, round(max(10, infantry) * fraction)))


def guard(b: dict[str, Any], requested: str, rule: str, tanks: int, med: int) -> str | None:
    """Return the live reason to use the shared fallback. Keep the original plan intact."""
    if requested == rule:
        return None
    if b["counter"] == "AIR":
        return "air_emergency"
    air = b.get("sightings", {}).get("AIR") or {}
    if requested == "A" and not (air.get("age", 999) <= 35 and air.get("count", 0) >= 2):
        return "no_air_report"
    size = b["marines"] + b["marauders"]
    if rule == "T" and size >= 12 and tanks < (3 if size >= 32 else 2):
        return "ground_firepower"
    if requested == "M" and size >= 18 and med >= 2 and tanks < 2:
        return "escort_balance"
    if requested == "T" and not med and tanks >= 3 and size >= 16:
        return "no_medivac"
    return None


def parse(answer: Any) -> tuple[str, str] | None:
    words = answer.upper().split() if isinstance(answer, str) else []
    if len(words) == 2 and words[0] in ROUTES and words[1] in MODES:
        return words[0], words[1]
    return None


def compare(b: dict[str, Any]) -> str:
    a = b["arsenal"]
    options = []
    actual = (a["tank"], a["med"], b["marauders"])
    for name, label in {"T": "攻城优先", "M": "机动医疗", "B": "均衡", "A": "枪兵对空"}.items():
        goal = goals(name, b["marines"] + b["marauders"], b["bases"], b["counter"])
        targets = goal["tank"], goal["med"], goal["marauder"]
        tank, med, marauder = (max(0, t - n) for t, n in zip(targets, actual, strict=True))
        minerals = 150 * tank + 100 * med + 100 * marauder
        gas = 125 * tank + 100 * med + 25 * marauder
        options.append(
            f"{name}{label}，目标{targets[0]}/{targets[1]}/{targets[2]}，缺{tank}/{med}/{marauder}，约{minerals}矿{gas}气"
        )
    return "坦克/医疗机/掠夺者，成本仅算缺口。" + "。".join(options)


def question(b: dict[str, Any]) -> str:
    intel = "、".join(b["species"]) or "未见"
    peak = " ".join(f"{k}峰值{v['count']}距今{v['age']}秒" for k, v in b["sightings"].items())
    a = b["arsenal"]
    prior = b.get("last_fight") or {}
    if b["species"]:
        stock = (a["tank"], a["med"], b["marauders"])
        short = []
        for route in ROUTES:
            g = goals(route, b["marines"] + b["marauders"], b["bases"], b["counter"])
            t, m, r = (max(0, g[k] - n) for k, n in zip(("tank", "med", "marauder"), stock, strict=True))
            short.append(f"{route}{t}/{m}/{r}({150 * t + 100 * m + 100 * r}/{125 * t + 100 * m + 25 * r})")
        return (
            f"SC2人族合成部队。近75秒见过{intel}，{peak}。"
            f"我方枪兵{b['marines']}掠夺{stock[2]}坦克{stock[0]}医疗机{stock[1]}，上次损失{prior.get('actual', 0):.0%}。"
            f"矿气{b['minerals']}/{b['gas']}，补坦/医/掠(矿/气) " + " ".join(short) + "。选未来205秒路线与战术。"
        )
    return (
        f"SC2人族合成部队。{int(b['now'])}秒，{b['bases']}矿，工人{b['workers']}，资源{b['minerals']}/{b['gas']}。"
        f"枪兵{b['marines']}掠夺{b['marauders']}坦克{a['tank']}医疗机{a['med']}，主力{b['formation']}，"
        f"攻防{a['weapons']}/{a['armor']}。现行{a['route']}，上次损失{prior.get('actual', 0):.0%}。"
        f"近75秒见过{intel}，{peak}。"
        "地面重装、远程范围伤害考虑T，空军考虑A，前线缺续航考虑M。"
        + compare(b)
        + "。未来205秒，选路线和战术（K拉扯 F集火 L稳阵），只答两字母，空格分隔。"
    )


def authorized(role: str, source: str, route: str, mode: str, rule: str, local: str) -> tuple[str, str]:
    """Only the configured dimension of a model reply may drive an automated match."""
    if not role:
        return route, mode
    use = source == "model"
    return (
        route if use and role in {"tech", "campaign"} else rule,
        "L" if role == "steady" else mode if use and role in {"tactics", "campaign"} else local,
    )
