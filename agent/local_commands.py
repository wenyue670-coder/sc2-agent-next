"""Only a complete, unambiguous utterance can authorize a local write."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .skills import STRUCTURE_ALIASES, Skill, all_unit_aliases

_STOP = re.compile(r"(?:请|先)?(?:停止|取消|暂停|停止当前|别再|别)(?:进攻|攻击|前压)(?:了)?")
_ORDER = re.compile(
    r"(?:再|多)?(?:建造|训练|生产|造|补|出|来|爆|憋|train)"
    r"(?:[1-9][0-9]{0,2}|[一二三四五六七八九两]?十[一二三四五六七八九]?|[一二三四五六七八九两]|点|些)?"
    r"(?:个|座|架|辆|只|条)?(.+)"
)
_ASK = re.compile(r"[?？]|吗|呢|怎么办|如何|可否|能否|应该|是不是|是否|几个|该不该|多少|建议")
_UNCERTAIN = re.compile(
    r"如果|等我|一旦|除非|假如|要是|以后|再说|之前|之后|他说|她说|听说|不要|别|禁止|取消|停止|不许|不用"
)


def normalized(text: str) -> str:
    clean = text.strip().rstrip("！!。").strip()
    return re.sub(r"^(?:请|帮我|给我|麻烦你|那)?(?:先)?\s*", "", clean).removesuffix("吧").strip()


def special(text: str, raw: str, instance_id: str) -> dict[str, Any] | None:
    word = normalized(text)
    if (_STOP.fullmatch(word) and word != "别前压") or word in {"别打了", "停火"}:
        return {"action": "runtime_op", "raw": raw, "op_payload": {"op": "stop_attack", "instance_id": instance_id}}
    if word in {"补人口", "补充人口", "造补给站", "建造补给站", "补给站", "造一个补给站", "补一个补给站"}:
        body: dict[str, Any] = {"op": "macro_command", "command": "build_supply"}
        if "补给站" in word:
            body["type_ref"] = "terran/supply_depot"
        return {"action": "runtime_op", "raw": raw, "op_payload": body}
    if word in {"开启自动运营", "打开自动运营", "关闭自动运营", "关掉自动运营"}:
        return {
            "action": "runtime_op",
            "raw": raw,
            "op_payload": {"op": "set_macro", "enabled": word.startswith(("开启", "打开"))},
        }
    if re.fullmatch(r"(?:还)?(?:能|可以)(?:再)?(?:造|训练)几[个只]?(?:机)?枪兵[？?吗]*", word):
        return {"action": "query_state", "raw": raw, "quantity_ref": "terran/marine"}
    return None


def complete_order(text: str, skill: Skill, result: dict[str, Any]) -> bool:
    """A keyword can identify a candidate. Only exact phrases and typed slots authorize it."""
    if result["action"] in {"query_state", "not_supported", "tactics_generate", "tactics_edit"}:
        return True
    word = normalized(text)
    if word in {"蹲着，别冲", "蹲着,别冲"}:
        return skill.id == "hold_ramp"
    if word in {"别磨蹭，前压", "别担心，前压", "对面来了快前压"}:
        return skill.id == "bio_push"
    if word in {"让一个scv移动", "移动一个单位", "单个移动"}:
        return skill.id == "move_group"
    if skill.id == "set_param":
        return re.fullmatch(r"(?:把\s*)?[a-z_][a-z0-9_]*\s*(?:改成|设为|调整为|调到)\s*[0-9]{1,4}", word) is not None
    if skill.id in {"train_unit", "build_structure"}:
        match = _ORDER.fullmatch(word.replace(" ", ""))
        aliases = all_unit_aliases() if skill.id == "train_unit" else STRUCTURE_ALIASES
        return bool(match and aliases.get(match[1]) == result["op_payload"]["type_ref"])
    return word in skill.keywords and word not in {"撤", "看看", "补人", "把"}


def requires_clarification(text: str) -> bool:
    return bool(_ASK.search(text) or _UNCERTAIN.search(text) or re.search(r"[，。；,;：:\n]", text.strip("。")))


def clarify(raw: str) -> dict[str, Any]:
    reply = "没有执行。请把需要立即执行的动作单独发给我，例如「暂停」「撤退」或「造三个枪兵」。"
    if "残血" in raw:
        reply = "没有执行。目前不能只撤回残血单位。可先发「暂停」，手动接管伤兵，再指定补兵数量。"
    return {"action": "chat", "raw": raw, "reply": reply}


def preview_sequence(
    text: str, raw: str, instance: str, lookup: Callable[[str, str], dict[str, Any] | None]
) -> dict[str, Any] | None:
    """Fully understood clauses can be shown together, never auto-submitted together."""
    parts = [s.strip() for s in re.split(r"(?:[，,。；;\n]\s*(?:然后|再)?|然后|接着)", text.strip("。"))]
    if not 2 <= len(parts) <= 5 or not all(parts) or _ASK.search(text) or _UNCERTAIN.search(text):
        return None
    candidates = []
    for part in parts:
        item = special(part, part, instance) or lookup(part, part)
        if not item or item.get("action") not in {"runtime_op", "flow_patch"}:
            return None
        candidates.append(item)
    commands = "、".join(f"「{p}」" for p in parts)
    return {
        "action": "preview",
        "raw": raw,
        "candidates": candidates,
        "reply": f"识别到 {len(parts)} 项操作，均未执行。请按需要逐条发送 {commands}。",
    }
