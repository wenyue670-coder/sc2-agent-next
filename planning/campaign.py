"""Bounded economic and technology choices over a multi-wave horizon."""

from typing import Any

CLASSIFIER = "实时 SC2 分类器。第一直觉作答。只输出一个候选字母，禁止解释。"
LIFETIME = 260
DECISION_AGE = 50
ROUTES = {
    "WEAPONS": "工程站升级步兵一攻，枪兵主力兼顾对空",
    "PLATING": "工程站升级步兵一防，抵御密集低伤攻击",
    "PIERCE": "兵营科技实验室，先混编掠夺者，再升步兵一攻",
}
ECONOMY = {
    "EXPAND": "安全且有余矿时开二矿，投产后转采并补到32工人",
    "HOLD": "保持当前基地数，资金优先给军队与科技",
}
UPGRADES = dict(
    WEAPONS="terran/infantry_weapons_1", PLATING="terran/infantry_armor_1", PIERCE="terran/infantry_weapons_1"
)
COUNTERS = {
    "HEAVY": {
        "roach",
        "lurker",
        "ultralisk",
        "stalker",
        "immortal",
        "colossus",
        "siege_tank",
        "siege_tank_sieged",
        "marauder",
        "thor",
    },
    "LIGHT": {"zergling", "baneling", "hydralisk", "marine", "zealot", "adept"},
    "AIR": {
        "mutalisk",
        "brood_lord",
        "banshee",
        "battlecruiser",
        "oracle",
        "void_ray",
        "carrier",
        "tempest",
        "liberator",
    },
}


def basis(b: dict[str, Any]) -> dict[str, str]:
    facts = {
        "ECON": f"{b['workers']}工人，{b['bases']}座已投产基地，矿{b['minerals']}，气{b['gas']}",
        "ARMY": f"枪兵{b['marines']}，掠夺者{b['marauders']}，完工兵营{b['bars']}，此前重损{b['losses']}波",
    }
    if b.get("rate"):
        facts["ECON"] += f"，近期约{b['rate']}矿/分"
    if b.get("spare"):
        facts["ECON"] += "，当前满足扩张预留"
    names = {"HEAVY": "重甲地面", "LIGHT": "轻型及密集地面", "AIR": "对地空军"}
    for k, v in b["sightings"].items():
        facts[k] = f"{names[k]}，近75秒单次最多{v['count']}，最近{v['age']}秒前可见"
    if not b["sightings"]:
        facts["FOG"] = "近75秒未见已分类作战部队，敌军构成未知"
    return facts


def options(b: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    tech = {k: v for k, v in ROUTES.items() if k != "PIERCE" or b["counter"] != "AIR"}
    eco = dict(ECONOMY)
    if b["expandable"] and b.get("second"):
        eco["EXPAND"] = "维持二矿，投产后转采并补到32工人"
    if not b["expandable"]:
        del eco["EXPAND"]
    return tech, eco


# Fixed codes never change when another option becomes unavailable.
CODES = {
    "A": ("WEAPONS", "HOLD"),
    "B": ("WEAPONS", "EXPAND"),
    "C": ("PLATING", "HOLD"),
    "D": ("PLATING", "EXPAND"),
    "E": ("PIERCE", "HOLD"),
    "F": ("PIERCE", "EXPAND"),
}


def signal(b: dict[str, Any]) -> str:
    return b["counter"] if b["counter"] in b["sightings"] else "ECON"


def recommend(b: dict[str, Any]) -> tuple[str, str, str]:
    """A deterministic competitor using only the same observations as the model."""
    active = b.get("plan")
    if b["attack"] and not b["armor"]:
        route = "PLATING"
    elif b["armor"] and not b["attack"]:
        route = "WEAPONS"
    elif (
        b["marauders"] < 3
        and not b["attack"]
        and (b["counter"] == "HEAVY" or b.get("opening_risk") and b["counter"] == "UNKNOWN")
    ):
        route = "PIERCE"
    elif b["counter"] == "LIGHT" and not b["attack"] and not b["armor"]:
        route = "PLATING"
    else:
        route = "WEAPONS"
    if active and b["researching"] and not (active["route"] == "PIERCE" and b["counter"] == "AIR"):
        route = active["route"]
    # A planned expansion still has to pass the shared live build guards.
    recovering = b["losses"] > 0 and b["marines"] + b["marauders"] < 10 and b["minerals"] < 800
    invest = b["second"] or (not recovering and (b["spare"] or (b["workers"] >= 19 and b["minerals"] >= 300)))
    a = b.get("arsenal") or {}
    if (
        a.get("active")
        and not b.get("pressure")
        and not a["danger"]
        and b["workers"] >= 20
        and b["marines"] + b["marauders"] >= 21
        and a["med"] + a["tank"] >= 2
    ):
        invest = True
    return route, "EXPAND" if b["expandable"] and invest else "HOLD", signal(b)


def prompt(b: dict[str, Any]) -> str:
    tech, eco = options(b)
    plan = b.get("plan")
    previous = f"当前{plan['route']} {plan['economy']}，余{max(0, int(plan['until'] - b['now']))}秒。" if plan else ""
    names = {"WEAPONS": "一攻", "PLATING": "一防", "PIERCE": "先掠夺者再一攻"}
    labels = {"EXPAND": "补工到32" if b["second"] else "扩张", "HOLD": "停扩保兵" if b["second"] else "守矿"}
    actions = [key + names[t] + labels[e] for key, (t, e) in CODES.items() if t in tech and e in eco]
    if plan:
        actions.append("K维持原案")
    flags = (" 正在研究" if b["researching"] else "") + (" 满足扩张预留" if b["spare"] else "")
    enemy = " ".join(f"{k}{v['count']}({v['age']}秒前仍见)" for k, v in b["sightings"].items()) or "未知"
    return (
        f"SC2人族步兵 {int(b['now'])}秒，选未来{LIFETIME}秒投资。{previous}"
        f"{b['workers']}工 {b['bases']}基地{'二矿在建' if b['second'] and b['bases'] < 2 else ''} {b['bars']}兵营 "
        f"枪兵{b['marines']} 掠夺者{b['marauders']} 余矿{b['minerals']} 气{b['gas']} "
        f"攻防{b['attack']}/{b['armor']}{flags}。重损{b['losses']}波。敌75秒峰值{enemy}。"
        "扩张等550矿6步兵，遇袭暂缓。重甲自动混编。只答一个字母。" + " ".join(actions)
    )


def parse(answer: Any, b: dict[str, Any]) -> tuple[str, ...] | None:
    if not isinstance(answer, str) or len(answer) > 72:
        return None
    parts = tuple(answer.upper().strip().split())
    tech, eco = options(b)
    if parts == ("K",) and b.get("plan"):
        return ("KEEP",)
    if len(parts) == 1 and parts[0] in CODES:
        parts = (*CODES[parts[0]], signal(b))
    if parts == ("KEEP",):
        return parts
    if len(parts) == 3 and parts[0] in tech and parts[1] in eco and parts[2] in basis(b):
        return parts
    return None


def valid(state: dict[str, Any], draft: dict[str, Any]) -> bool:
    b = state.get("campaign") or {}
    if not b.get("available"):
        return False
    choice = parse(draft.get("answer"), b)
    # More of the same previously sighted unit type now confirms the stated reason.
    confirmed = bool(
        choice
        and len(choice) == 3
        and draft.get("counter") == "UNKNOWN"
        and b["counter"] in {"HEAVY", "LIGHT"}
        and b["counter"] == choice[2]
    )
    return bool(
        choice
        and not state.get("result")
        and state.get("running") is not False
        and draft["session_id"] == state.get("session_id")
        and draft["revision"] == state.get("control_revision")
        and 0 <= b["now"] - draft["at"] <= DECISION_AGE
        and b["identity"] == draft["identity"]
        and (b["counter"] == draft["counter"] or confirmed)
        and b.get("generation") == draft.get("generation")
    )
