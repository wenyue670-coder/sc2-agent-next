"""Bounded response choices for a particular setback; no free-form unit commands."""

from typing import Any

LABELS = {
    "R": "抢补步兵，敌情过期后较早降低集结门槛",
    "M": "稳步集结，优先扩充兵营，保留更大兵力缓冲",
    "P": "针对重甲，优先科技实验室和掠夺者",
    "W": "恢复矿线，优先补工人后补兵",
}
MAX_AGE = 38


def board(b: dict[str, Any], battle: dict[str, Any], phase: str, order: dict[str, Any] | None) -> dict[str, Any] | None:
    event = battle.get("setback")
    if not event or phase not in {"retreat", "regroup"}:
        return None
    age = b["now"] - event["start"]
    if not 0 <= age < 105:
        return None
    codes = ["R", "M"]
    if b["counter"] == "HEAVY" and b["bars"] >= 2 and b["marauders"] < 6:
        codes.append("P")
    if b["workers"] < (27 if b["bases"] >= 2 else 17):
        codes.append("W")
    army = b["marines"] + b["marauders"]
    if "W" in codes and b["workers"] < 14 and army >= 8:
        rule = "W"
    elif "P" in codes and b["gas"] >= 25 and b["marauders"] < 3:
        rule = "P"
    elif event["crossing"] or event["heavy"] and army < event["total"]:
        rule = "M"
    else:
        rule = "R"
    if b.get("remaining") is not None and b["remaining"] < 95:
        rule = "R"
    return dict(
        **event,
        age=round(age, 1),
        phase=phase,
        choices=codes,
        rule=rule,
        target=battle.get("decision", {}).get("required_wave", event["initial"]),
        open=bool(b["available"] and not order and age < 70),
        active=dict(order) if order else None,
    )


def question(b: dict[str, Any]) -> str:
    r = b["recovery"]
    contacts = " ".join(f"{k}{v['count']}({v['age']}秒前)" for k, v in b["sightings"].items()) or "未知"
    remaining = b.get("remaining")
    situation = "回防重损" if r.get("defense") else "途中遇阻" if r["crossing"] else "交战后撤"
    return (
        f"SC2人族逆风重整，{int(b['now'])}秒，{'余' + str(remaining) + '秒' if remaining is not None else '不限时'}。"
        f"上波{r['total']}损失{r['missing']}，{situation}，"
        f"撤前局部战力我{r['previous_power']}敌{r['previous_enemy']}，此后已过{int(r['age'])}秒。"
        f"枪兵{b['marines']} 掠夺者{b['marauders']}，目标集结{r['target']}，累计重损{b['losses']}波。"
        f"{b['bases']}基地{b['workers']}工{b['bars']}兵营，矿{b['minerals']}气{b['gas']}，"
        f"攻防{b['attack']}/{b['armor']}，近75秒敌峰值{contacts}。"
        "只决定这波恢复，估计敌情与生产速度，避免逐批送兵或盲等。只答一个字母。"
        + " ".join(code + LABELS[code] for code in r["choices"])
    )


def valid(state: dict[str, Any], draft: dict[str, Any]) -> bool:
    b = state.get("campaign") or {}
    r = b.get("recovery") or {}
    return bool(
        b.get("available")
        and r.get("open")
        and not state.get("result")
        and state.get("running") is not False
        and state.get("session_id") == draft.get("session_id")
        and state.get("control_revision") == draft.get("revision")
        and r["id"] == draft.get("episode")
        and draft.get("mode") in r["choices"]
        and b["identity"] == draft.get("identity")
        and b["generation"] == draft.get("generation")
        and b["counter"] == draft.get("counter")
        and 0 <= b["now"] - draft["at"] <= MAX_AGE
    )
