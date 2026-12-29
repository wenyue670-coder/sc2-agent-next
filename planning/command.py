"""Observed choices only. No commands, coordinates, free-form claims or unit ids from a model."""

import re
from typing import Any

MAX_AGE = 38
DURATION = {"MASS": 100, "LINK": 45, "COLUMN": 55, "SCOUT": 45}


def board(state: Any, world: Any, free: Any, forecast: dict[str, Any], macro: bool) -> dict[str, Any]:
    if not state or state.status != "RUNNING" or state.ir.source.get("strategy_id") != "sustain_push":
        return {}
    memory = state.variables.get("_battle", {})
    d = memory.get("decision", {})
    f = d.get("field", {})
    if not f or d.get("time") != world.game_time or not state.ir.params.get("adaptive", True):
        return {}
    order = state.variables.get("_command_posture", {})
    phase = state.active_step_id
    front, required = f["front"], d["required_wave"]
    armed = d.get("local_enemy_power", 0)
    idle = sum(u.unit_ref in free and u.type_ref == "terran/marine" and not u.orders for u in world.units)
    visible = d.get("visible_sites", 0)
    safe = not (
        forecast.get("inbound")
        or d["reason"] in {"defend_home", "local_force_disadvantage"}
        or d.get("early_defense")
        or memory.get("phase") != phase
    )
    choices: dict[str, str] = {}
    target = min(44, required + 8)
    if safe and not order:
        if phase in {"retreat", "regroup"} and macro and max(front, required) < target:
            choices["MASS"] = f"{target}人再出发，兵力较集中，较晚接敌，额外集结最多100秒"
        if phase == "attack" and front >= 10 and not armed:
            age = world.game_time - memory.get("attack_since", world.game_time)
            if not state.variables.get("_reinforcement_batch"):
                if age < 30:
                    choices["LINK"] = "安静路段最早第12秒派至少3人增援，常规为第30秒，代价是小队更分散"
                choices["COLUMN"] = "安静路段把下一批增援从至少3人改为至少10人，降低沿途损耗，前线需多等"
            if not visible and not f["scouting"]:
                choices["SCOUT"] = "允许仅有1名健康空闲枪兵时提前探矿，保留待出发的增援，代价是少1名后备"
    return dict(
        phase=phase,
        wave=memory.get("attack_since"),
        started=state.strategy_start_time,
        visible=visible,
        known=d.get("known_sites", 0),
        required=required,
        target=target,
        own=d.get("own_power", 0),
        threat=armed,
        front=front,
        idle=idle,
        losses=d.get("failed_waves", 0),
        previous=memory.get("previous_wave"),
        defeats=d.get("outmatched_waves", 0),
        busy=f["reinforcing"],
        scouts=f["scouting"],
        returning=f["returning"],
        checked=f["checked"],
        safe=safe,
        active=dict(order) if order else None,
        choices=choices,
    )


def evidence(state: dict[str, Any]) -> dict[str, str]:
    b = state["command_board"]
    facts = state.get("battlefield", {})
    signals = {"FORCE": f"主力{b['front']}人，当前集结门槛{b['required']}人"}
    history = state.get("opening_history") or {}
    if history and b["phase"] == "regroup" and b["wave"] is None and history["size"] == b["required"]:
        signals["HISTORY"] = (
            f"同地图同难度历史{history['games']}局，首波{history['size']}人有{history['retreats']}局在60秒内撤退。"
            "只代表过往记录，扩大首波的效果未知"
        )
    if last := b.get("previous"):
        exit_label = "撤退" if last["exit"] == "retreat" else "重组"
        signals["LOSS"] = (
            f"上波{last['start']}人出发，{last['seconds']}秒后{exit_label}，含已合流增援共{last['total']}人，"
            f"当时已损失{last['missing']}人。累计重损{b['losses']}波，战力不利撤退{b['defeats']}波"
        )
    if not b["visible"]:
        signals["FOG"] = f"未见敌方建筑，历史位置{b['known']}处，已核查{b['checked']}次"
    else:
        signals["SITE"] = f"可见敌方建筑{b['visible']}座"
    if b["phase"] == "attack":
        signals["RESERVE"] = (
            f"空闲枪兵{b['idle']}，在途增援{b['busy']}，外出侦察{b['scouts']}，返程侦察{b['returning']}"
        )
    change = facts.get("change") or {}
    if change:
        signals["TREND"] = f"近{change['seconds']}秒战斗单位净变化{change['army']:+d}，含新兵"
    return signals


def prompt(state: dict[str, Any]) -> str:
    b = state["command_board"]
    facts = state["battlefield"]
    players = state["players"]
    me = players.get("0") or players[0]
    ready = [
        p
        for p in state["buildings"]
        if p.get("owner") == 0 and p.get("type_ref") == "terran/barracks" and (p.get("progress") or 0) >= 1
    ]
    if b["phase"] in {"regroup", "retreat"}:
        keep = f"{b['required']}人出发，较早接敌，单波兵力较少"
        task = "决定这一波多少人出发。比较尽早接敌和主力损失风险。"
    else:
        keep = "按常规节奏增援侦察，保留机动性，可能错过支援或情报窗口"
        task = "决定现在怎样支援前线。比较缺少情报、小队被截和主力孤立的风险。"
    options = {**b["choices"], "KEEP": keep}
    enemy = "、".join(f"{k.split('/')[-1]}×{v}" for k, v in list(facts.get("enemy", {}).items())[:5])
    stage = {"regroup": "集结", "retreat": "撤退途中，只预定重组后的出发门槛，不改变撤退", "attack": "推进"}[b["phase"]]
    return (
        f"星际争霸II人族步兵指挥。{task}优先看与选项直接相关的战绩，净增兵力不等于交战占优。{int(state['game_time'])}秒，{stage}。"
        f"战斗单位共{facts['army']}，重伤{facts['wounded']}。矿{me['minerals']}，人口{me['supply_used']}/{me['supply_cap']}，"
        f"已建兵营{len(ready)}，可见敌军{enemy or '无'}。没看见不等于没有。\n"
        "依据（只能选一个）\n"
        + "\n".join(f"{k} {v}" for k, v in evidence(state).items())
        + "\n策略（只能选一个）\n"
        + "\n".join(f"{k} {v}" for k, v in options.items())
        + "\n快速单选。只输出两个英文代号，用空格分隔，策略在前，依据在后。不要解释。"
    )


def parse(text: Any, state: dict[str, Any]) -> tuple[str, str] | None:
    if not isinstance(text, str) or len(text) > 64:
        return None
    match = re.fullmatch(r"([A-Z]+)[ \t]+([A-Z]+)", text.strip().upper())
    if match and match[1] in {*state["command_board"]["choices"], "KEEP"} and match[2] in evidence(state):
        return match[1], match[2]
    return None


def valid(state: dict[str, Any], draft: dict[str, Any]) -> bool:
    b = state.get("command_board") or {}
    return bool(
        b.get("safe")
        and not b.get("active")
        and draft["session_id"] == state.get("session_id")
        and not state.get("result")
        and state.get("running") is not False
        and draft["revision"] == state.get("control_revision")
        and 0 <= state["game_time"] - draft["at"] <= MAX_AGE
        and draft["basis"] == basis(b)
        and draft["evidence"] in evidence(state)
        and (draft["choice"] == "KEEP" or draft["choice"] in b["choices"])
    )


def basis(b: dict[str, Any]) -> list[Any]:
    # A retreat can prepare the *next* regroup of this same wave. Crossing
    # an attack boundary always changes either phase or attack_since.
    phase = "regroup" if b["phase"] == "retreat" else b["phase"]
    return [phase, b["started"], b["wave"], b["required"], bool(b["visible"]), b["losses"]]
