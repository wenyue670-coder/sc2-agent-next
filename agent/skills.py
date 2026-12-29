"""StarCraft II skill library for the Agent.

A skill is a named, reusable SC2 action (or tactic intent) that the router can
select deterministically from Chinese/English keywords, or that an API-based LLM
can choose from a short catalog.  This keeps the design simple: the LLM stays an
API service and does not need local models/GPU; SC2 execution stays on the
existing framework (flow patches, runtime ops, tactics generation).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

logger = logging.getLogger(__name__)

UNIT_ALIASES = {
    "农民": "terran/scv",
    "矿工": "terran/scv",
    "scv": "terran/scv",
    "枪兵": "terran/marine",
    "机枪兵": "terran/marine",
    "医疗艇": "terran/medivac",
    "坦克": "terran/siege_tank",
    "攻城坦克": "terran/siege_tank",
    "地狱火": "terran/hellion",
    "火车": "terran/hellion",
    "大和": "terran/battlecruiser",
    "探机": "protoss/probe",
    "probe": "protoss/probe",
    "叉叉": "protoss/zealot",
    "狂热者": "protoss/zealot",
    "追猎": "protoss/stalker",
    "不朽": "protoss/immortal",
    "巨像": "protoss/colossus",
    "航母": "protoss/carrier",
    "虚空": "protoss/void_ray",
    "工蜂": "zerg/drone",
    "雄蜂": "zerg/drone",
    "drone": "zerg/drone",
    "小狗": "zerg/zergling",
    "跳虫": "zerg/zergling",
    "蟑螂": "zerg/roach",
    "刺蛇": "zerg/hydralisk",
    "飞龙": "zerg/mutalisk",
    "雷兽": "zerg/ultralisk",
    "毒爆": "zerg/baneling",
}

# 建筑别名。兵营/星港有各自的专用技能（build_production / build_air），这里收其余的：
# 没有这张表，"造一个工程站" 只能掉进闲聊兜底——不是模型不懂，是系统压根没有这个动作。
STRUCTURE_ALIASES = {
    "工程站": "terran/engineering_bay",
    "工程海湾": "terran/engineering_bay",
    "地堡": "terran/bunker",
    "碉堡": "terran/bunker",
    "重工厂": "terran/factory",
    "兵工厂": "terran/factory",
    "军械库": "terran/armory",
    "气矿": "terran/refinery",
    "瓦斯": "terran/refinery",
    "精炼厂": "terran/refinery",
    "导弹塔": "terran/missile_turret",
    "雷达塔": "terran/sensor_tower",
    "幽灵学院": "terran/ghost_academy",
    "水晶": "protoss/pylon",
    "折跃门": "protoss/gateway",
    "传送门": "protoss/gateway",
    "控制核心": "protoss/cybernetics_core",
    "光子炮": "protoss/photon_cannon",
    "同化核心": "protoss/assimilator",
    "虫池": "zerg/spawning_pool",
    "孵化池": "zerg/spawning_pool",
    "刺蛇塘": "zerg/hydralisk_den",
    "萃取厂": "zerg/extractor",
    "孢子塔": "zerg/spore_crawler",
}


@lru_cache(maxsize=1)
def all_unit_aliases() -> dict[str, str]:
    """所有单位的中文名与别名 → type_ref，直接取自 catalog。

    手写的 UNIT_ALIASES 只有 28 条、以人族为主：玩家说"雷兽""不朽者""解放者""风暴战舰"
    一律不认识。catalog 里每个单位都带 display_name_zh 和 aliases_zh，没有理由再维护
    第二份名单——新增单位只要有数据就自动可叫。手写表作为补充别名保留。
    """
    from game import GameCatalog

    mapping: dict[str, str] = {}
    try:
        for entry in GameCatalog.load_all().units:
            for name in (entry.display_name_zh, *entry.aliases_zh):
                if name:
                    mapping.setdefault(name, entry.id)
    except Exception:  # pragma: no cover - catalog 缺失时退回手写表
        # 静默退回等于让玩家以为"叫不出这个单位"本来就是设计如此。仓库里有一条测试
        # 专门禁止主链路吞异常（tests/core/test_no_silent_failures.py）。
        logger.warning("catalog 读取失败，单位别名退回手写表", exc_info=True)
    for name, type_ref in UNIT_ALIASES.items():
        mapping.setdefault(name, type_ref)
    return mapping


def unit_alias_keys() -> tuple[str, ...]:
    """长名优先，避免"圣堂武士"把"高阶圣堂武士"截掉。"""
    return tuple(sorted(all_unit_aliases(), key=len, reverse=True))


# 生产动词。"把农民都拉去打架"里也有"农民"，但那不是在下生产命令——
# 少了这道闸，玩家的一句吐槽会变成一次花钱的训练。
TRAIN_VERBS = ("造", "训练", "出", "补", "来", "生产", "爆", "憋", "train")

# 问句标记。"看看现在多少人口"是在问，不是让我派农民出门。
QUESTION_MARKS = ("多少", "几个", "吗", "呢", "怎么样", "什么", "如何", "?", "？")

_CN_DIGITS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_VAGUE_MANY = ("几", "点", "些", "多", "一批")
_COUNT_RE = re.compile(r"(\d+|[一二两三四五六七八九十]{1,3})\s*(?:个|座|辆|架|只|条|队|批)?")


def _cn_to_int(token: str) -> int | None:
    """三 / 十 / 十一 / 二十 / 二十三 —— 中文数量词（006 P1-8）。"""
    if token.isdigit():
        return int(token)
    if "十" not in token:
        return _CN_DIGITS.get(token)
    tens_text, _, ones_text = token.partition("十")
    if (tens_text and tens_text not in _CN_DIGITS) or (ones_text and ones_text not in _CN_DIGITS):
        return None
    tens = _CN_DIGITS[tens_text] if tens_text else 1
    return tens * 10 + (_CN_DIGITS[ones_text] if ones_text else 0)


def parse_count(message: str, default: int = 1, cap: int | None = None) -> int:
    """「造三个机枪兵」里的三。

    数量词是玩家最直觉的表达方式，而此前 11 条真机用例里没有一条被解析过：
    「造三个机枪兵」造 1 个、「多造点农民」+1。丢掉数量等于只听懂了一半。

    这里不再截断：玩家说二十就是二十，由执行层按 MACRO_COUNT_CAP 截断并**说明**，
    否则解析器悄悄砍成 8，玩家永远不知道自己被削了。
    """
    match = _COUNT_RE.search(message)
    if match:
        value = _cn_to_int(match.group(1))
        if value is not None:
            return max(1, value if cap is None else min(value, cap))
    if any(k in message for k in _VAGUE_MANY):
        return 3
    return default


def detect_race(text: str) -> str:
    if any(k in text for k in ("神族", "星灵", "protoss")):
        return "protoss"
    if any(k in text for k in ("虫族", "异虫", "zerg")):
        return "zerg"
    if any(k in text for k in ("人族", "人类", "terran")):
        return "terran"
    for alias, type_ref in UNIT_ALIASES.items():
        if alias in text:
            return type_ref.split("/", 1)[0]
    return "terran"


@dataclass(frozen=True)
class Skill:
    id: str
    name_zh: str
    description: str
    keywords: tuple[str, ...]
    build: Callable[[str, str, str, str], dict[str, Any] | None]

    def matched_keyword(self, message: str) -> str | None:
        """Which keyword fired, so callers can reason about *how* it was phrased."""
        for keyword in self.keywords:
            if keyword in message:
                return keyword
        return None

    def try_build(
        self,
        message: str,
        raw: str,
        instance_id: str,
        group_id: str,
    ) -> dict[str, Any] | None:
        if self.matched_keyword(message) is None:
            return None
        return self.build(message, raw, instance_id, group_id)


def _tactics_edit(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    m = re.search(
        r"(?:编辑|修改|调整|改)\s*(?:一下|这个|当前)?\s*[^：:]{0,20}?(?:战术|脚本|打法)\s*[：:]\s*(.+)",
        message,
        re.IGNORECASE,
    )
    if not m:
        return None
    return {
        "action": "tactics_edit",
        "raw": raw,
        "description": m.group(1).strip(),
        "race": detect_race(message),
    }


def _tactics_generate(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    # "生成战术：小狗包夹" - everything after the colon is the description.
    m = re.search(
        r"(?:生成|写|创建|做)\s*(?:一个|一套)?\s*[^：:]{0,20}?(?:战术|脚本|打法)\s*[：:]\s*(.+)",
        message,
        re.IGNORECASE,
    )
    if m:
        description = m.group(1).strip()
    else:
        # "生成一个虫族快速扩张的战术" - no colon. Without this branch the message
        # falls through to keyword matching and "扩张" executes an actual expansion,
        # i.e. asking for a script silently issued a command (ADR-0038).
        m = re.search(
            r"(?:生成|写|创建|做)\s*(?:一个|一套|个)?\s*(.{0,30}?)(?:的)?\s*(?:战术|脚本|打法)",
            message,
            re.IGNORECASE,
        )
        if not m:
            return None
        description = m.group(1).strip()
    if len(description) < 2:
        # "生成战术" with no content: let the chat layer ask what kind, do not
        # generate an empty script.
        return None
    return {
        "action": "tactics_generate",
        "raw": raw,
        "description": description,
        "race": detect_race(message),
    }


def _tactics_apply(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {"action": "tactics_apply", "raw": raw}


def _hold_ramp(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "flow_patch",
        "raw": raw,
        "patch": {
            "op": "attach_strategy",
            "instance_id": instance_id,
            "strategy_ref": "hold_ramp",
            "bindings": {"main": group_id},
            "params": {"hold_region": "ramp", "min_units": 8},
        },
    }


def _bio_push(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "flow_patch",
        "raw": raw,
        "patch": {
            "op": "attach_strategy",
            "instance_id": instance_id,
            "strategy_ref": "bio_push",
            "bindings": {"main": group_id},
            "params": {"min_marines": 8, "min_medivacs": 1, "target_region": "enemy_natural"},
        },
    }


def _retreat(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "flow_patch",
        "raw": raw,
        "patch": {"op": "detach_strategy", "instance_id": instance_id},
        "retreat_group_id": group_id,
    }


def _pause(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "pause_strategy", "instance_id": instance_id},
    }


def _resume(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "resume_strategy", "instance_id": instance_id},
    }


def _refill(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "refill_group", "group_id": group_id},
    }


def _train_unit(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    if not any(verb in message for verb in TRAIN_VERBS):
        # 单位别名出现 != 玩家在下生产命令。实测反例：「把农民都拉去打架」
        # 命中别名"农民"，系统回了"好的，训练工程车"——答非所问还花了钱。
        return None
    aliases = all_unit_aliases()
    for alias in unit_alias_keys():
        if alias in message:
            return {
                "action": "runtime_op",
                "raw": raw,
                "op_payload": {
                    "op": "macro_command",
                    "command": "train_unit",
                    "type_ref": aliases[alias],
                    "count": parse_count(message),
                },
            }
    return None


def _build_structure(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    for alias, type_ref in STRUCTURE_ALIASES.items():
        if alias in message:
            return {
                "action": "runtime_op",
                "raw": raw,
                "op_payload": {
                    "op": "macro_command",
                    "command": "build_structure",
                    "type_ref": type_ref,
                    "count": parse_count(message),
                },
            }
    return None


def _query_state(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    """玩家问一句现状，就该答一句现状——而不是派个农民出门。"""
    return {"action": "query_state", "raw": raw}


def _expand(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "macro_command", "command": "expand"},
    }


def _build_production(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "macro_command", "command": "build_production", "count": parse_count(message)},
    }


def _research(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "macro_command", "command": "research"},
    }


def _build_air(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "macro_command", "command": "build_air"},
    }


def _look(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    if any(mark in message for mark in QUESTION_MARKS):
        # "看看"既是侦察关键词也是问句开头。命中子串不等于意图确定：
        # 实测「看看我现在多少人口」被判成侦察，结果既没回答也没派兵。
        return None
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {"op": "macro_command", "command": "scout"},
    }


def _not_supported(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {"action": "not_supported", "raw": raw, "reason": "该指令已识别但尚未接入具体战术"}


def _set_param(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    m = re.search(r"把\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:改成|设为|调整为|调到|设为)\s*(\d+)", message)
    if m:
        return {
            "action": "flow_patch",
            "raw": raw,
            "patch": {
                "op": "set_param",
                "instance_id": instance_id,
                "path": m.group(1),
                "value": int(m.group(2)),
            },
        }
    m = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:改成|设为|调整为|调到)\s*(\d+)", message)
    if m:
        return {
            "action": "flow_patch",
            "raw": raw,
            "patch": {
                "op": "set_param",
                "instance_id": instance_id,
                "path": m.group(1),
                "value": int(m.group(2)),
            },
        }
    return None


def _move_group(message: str, raw: str, instance_id: str, group_id: str) -> dict[str, Any] | None:
    return {
        "action": "runtime_op",
        "raw": raw,
        "op_payload": {
            "op": "macro_command",
            "command": "move_group",
            "single": ("一个" in message) or ("单个" in message) or ("1个" in message),
        },
    }


DEFAULT_SKILLS: tuple[Skill, ...] = (
    # 提问优先于执行：放在最前，否则"看看现在多少人口"会被侦察技能截胡。
    Skill(
        "query_state",
        "查询状态",
        "回答当前人口/资源/兵力等现状问题",
        ("多少人口", "人口多少", "多少矿", "多少农民", "多少兵", "现在多少", "什么情况", "现在怎么样"),
        _query_state,
    ),
    Skill("tactics_edit", "编辑战术", "修改最近生成的战术脚本", ("战术", "脚本", "打法"), _tactics_edit),
    Skill("tactics_generate", "生成战术", "用自然语言生成可执行战术脚本", ("战术", "脚本", "打法"), _tactics_generate),
    Skill(
        "tactics_apply",
        "应用战术",
        "把最近生成的战术绑定到当前兵权组",
        ("应用战术", "启用战术", "用这个战术", "应用脚本", "启用脚本"),
        _tactics_apply,
    ),
    Skill(
        "hold_ramp",
        "守家/防守",
        "切换到守斜坡/守二矿策略",
        ("蹲", "别冲", "别出门", "守着", "守家", "防守", "猥琐", "龟缩", "稳住", "别浪"),
        _hold_ramp,
    ),
    Skill(
        "bio_push",
        "前压/进攻",
        "切换到两船兵前压策略",
        ("前压", "进攻", "一波", "all in", "allin", "冲", "上吧", "打过去", "推家"),
        _bio_push,
    ),
    Skill("retreat", "撤退", "取消当前策略并撤退", ("撤退", "后撤", "回家", "撤", "跑路"), _retreat),
    Skill("pause", "暂停", "暂停当前策略", ("暂停", "停一下", "别动", "等我", "停手"), _pause),
    Skill("resume", "恢复", "恢复当前策略", ("恢复", "继续", "接着打", "开工"), _resume),
    Skill("refill", "补兵", "补充当前兵权组", ("补兵", "补人", "补枪兵", "补一下"), _refill),
    Skill("move_group", "移动", "让当前兵权组/单位向前移动一段距离", ("移动", "往前走", "向前走", "move"), _move_group),
    Skill(
        # Listed BEFORE train_unit on purpose. train_unit's keywords are every unit alias,
        # and 枪兵 is one of them - so 造兵营 matched train_unit (via 枪兵) and the player
        # asking for another barracks got a marine instead. Specific beats generic.
        "build_production",
        "造兵营",
        "建造生产建筑",
        ("造兵营", "造兵营房", "补兵营", "补一个兵营", "建造兵营", "补充兵营", "造生产建筑"),
        _build_production,
    ),
    Skill(
        # 放在 train_unit 之前：结构别名比单位别名更具体（"气矿"不该被当成造兵）。
        "build_structure",
        "造建筑",
        "建造指定建筑（工程站/地堡/气矿等）",
        tuple(STRUCTURE_ALIASES.keys()),
        _build_structure,
    ),
    Skill("train_unit", "造兵", "训练指定单位", unit_alias_keys(), _train_unit),
    Skill("expand", "开矿", "建造新基地扩张", ("开矿", "二矿", "扩张", "开二矿"), _expand),
    Skill("research", "研究", "研究科技升级", ("研究兴奋剂", "研究升级", "研究科技", "研究"), _research),
    Skill(
        "build_air",
        "造空军",
        "建造空军单位/建筑",
        ("造空军", "造航母", "造飞龙", "出空军", "造星港", "造星际港"),
        _build_air,
    ),
    Skill("look", "侦查", "执行侦查/探路", ("侦察", "侦查", "探路", "探下路", "看看", "探一下"), _look),
    Skill(
        "not_supported", "未接入战术", "已识别但尚未接入具体战术", ("空投", "骚扰", "多线", "两船兵"), _not_supported
    ),
    Skill("set_param", "修改参数", "修改当前策略的数值参数", ("把", "改成", "设为", "调到", "调整"), _set_param),
)


class SkillLibrary:
    """Ordered catalog of SC2 skills used by the router."""

    def __init__(self, skills: tuple[Skill, ...] | list[Skill] | None = None) -> None:
        self.skills: list[Skill] = list(skills or DEFAULT_SKILLS)

    def match(
        self,
        message: str,
        raw: str,
        instance_id: str = "main",
        group_id: str = "main_group",
    ) -> dict[str, Any] | None:
        found = self.match_with_skill(message, raw, instance_id, group_id)
        return None if found is None else found[1]

    def match_with_skill(
        self,
        message: str,
        raw: str,
        instance_id: str = "main",
        group_id: str = "main_group",
    ) -> tuple[Skill, dict[str, Any]] | None:
        """Same as match(), but also reports *which* skill fired.

        The router needs the skill itself to decide whether the player was giving
        the command, asking what it means, or forbidding it outright (ADR-0038).
        """
        for skill in self.skills:
            result = skill.try_build(message, raw, instance_id, group_id)
            if result is not None:
                return skill, result
        return None

    def describe(self) -> str:
        return "\n".join(f"- {skill.id}: {skill.name_zh} — {skill.description}" for skill in self.skills)

    def build(
        self,
        skill_id: str,
        message: str,
        raw: str,
        instance_id: str = "main",
        group_id: str = "main_group",
    ) -> dict[str, Any] | None:
        for skill in self.skills:
            if skill.id == skill_id:
                return skill.build(message, raw, instance_id, group_id)
        return None
