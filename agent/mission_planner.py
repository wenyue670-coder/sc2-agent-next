"""Compile common Chinese sequences locally. A model may propose a typed draft only."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

import httpx

from game import GameCatalog
from planning.mission import BASE, SUPPLY, Mission, Step, choices

from .skills import STRUCTURE_ALIASES, all_unit_aliases, parse_count

PREFIX = re.compile(r"^(?:请|帮我|请帮我)?(?:制定(?:一个|一份)?(?:多步)?计划|多步任务|任务规划|规划|计划)[：:\s]*")
BLOCK = re.compile(
    r"[?？]|别|不许|不要|禁止|暂停|停止|取消|不能|不打|不准|不想|听说|他说|她说|不进攻|不前压|不出击|不反打|先不|能否|可否|是否|应该|如果|一旦|除非|残血|为何|怎么|吗|呢"
)
NOTIFY = re.compile(r"等(?:到)?我(?:通知|下令|确认|说继续|发令)")
NUMBER = r"([1-9][0-9]{0,3}|[一二两三四五六七八九十]{1,3})"
ATTACK = re.compile(
    r"^(?:请|先|最后|准备好后|兵力充足后|随后|开始|发起|全军|向敌方二矿)*(?:前压|进攻|进击|反打|出击|压上|推过去)(?:敌方二矿|对方二矿|敌人)?$"
)
SPLIT = re.compile(r"(?:[，,。；;\n]+|然后|接着|之后|再)+")
SIMPLE = {
    "守家": "hold",
    "防守": "hold",
    "守坡": "hold",
    "前压": "push",
    "进攻": "push",
    "补人口": "supply",
    "开矿": "expand",
    "开二矿": "expand",
}


def _parse(part: str, race: str) -> Step | None:
    part = re.sub(r"^(?:先|请|帮我)", "", part)
    if part in SIMPLE:
        return Step(action=SIMPLE[part])  # type: ignore[arg-type]
    if NOTIFY.fullmatch(part):
        return Step(action="wait_signal")
    match = re.fullmatch(r"(?:等|等到|等有|等到有|攒到|凑够|达到)" + NUMBER + r"(?:个|名|架|只)?(.+)", part)
    if match:
        count = parse_count(match[1], default=0)
        if match[2] in {"矿", "水晶", "晶矿"}:
            return Step(action="wait_minerals", count=count)
        if match[2] in {"人口", "空余人口", "剩余人口"}:
            return Step(action="wait_supply", count=count)
        if ref := all_unit_aliases().get(match[2]):
            return Step(action="wait_units", count=count, type_ref=ref)
        return None
    match = re.fullmatch(r"(?:建造|造|训练|生产|补|建|出)(?:" + NUMBER + r")?(?:个|名|只|架|座|辆)?(.+)", part)
    if not match:
        return None
    name = match[2]
    n = parse_count(match[1], default=0) if match[1] else 1
    unit = all_unit_aliases().get(name) or next((k for k, v in choices(race).items() if v == name), None)
    building = STRUCTURE_ALIASES.get(name) or next((k for k, v in choices(race, True).items() if v == name), None)
    if n == 1 and (unit or building) == SUPPLY.get(race):
        return Step(action="supply")
    if n == 1 and building == BASE.get(race):
        return Step(action="expand")
    if unit:
        return Step(action="train", type_ref=unit, count=n)
    if building:
        return Step(action="build", type_ref=building, count=n)
    return None


RESIZE = (
    r"(?:后续|下(?:一)?批|第二批|第2批)(?:的)?(?:增援|训练|生产|数量)?(?:改为|改成|调到|调整为|缩减为|减少到|减到|减为|只要|只造|只训练)"
    + NUMBER
    + r"(?:个|名|架|只|辆)?([^，,。；;\s]+)"
)
ONLY_RESIZE = re.compile(
    r"(?:第一批继续(?:生产|训练)?[，,。])?(?:请)?(?:把)?"
    + RESIZE
    + r"(?:[，,。]只修改第[二2]批)?(?:[，,。]保持(?:原|当前)战术)?"
)


def requested_batch(text: str, race: str) -> Step | None:
    """Recognize an explicit new size for the next batch, never infer it from history."""
    found = re.findall(RESIZE, text)
    if len(found) != 1:
        return None
    n, name = found[0]
    step = _parse("训练" + n + "个" + name, race)
    return step if step and step.action == "train" else None


BATCHES = re.compile(
    r"(?:(结合|根据)(?:当前)?(?:战况|局势|产能)[，,])?分"
    + NUMBER
    + r"批(?:训练|生产|造)([^，,。；;\s]+)[，,]每批"
    + NUMBER
    + r"(?:个|名|只|辆|架)?(?:[，,。]只安排这"
    + NUMBER
    + r"批)?(?:[，,。]保持(?:原|当前)战术)?"
)


@lru_cache(maxsize=1)
def _unit_catalog() -> GameCatalog:
    return GameCatalog.load_all()


def batch_plan(text: str, race: str, situation: str, client: Any) -> tuple[Mission, str] | None:
    """Compile exact orders locally. Ask for timing only if the player requests analysis."""
    match = BATCHES.fullmatch(text)
    if not match:
        return None
    batches = parse_count(match[2], default=0)
    if not 2 <= batches <= 4 or (match[5] and parse_count(match[5], default=0) != batches):
        raise ValueError("请明确指定 2 至 4 批，前后批数需要一致。")
    step = _parse("训练" + match[4] + "个" + match[3], race)
    if not step or step.action != "train" or step.type_ref not in choices(race) or not step.count:
        raise ValueError("请指定本族可训练的单位和每批数量。")
    if not match[1]:
        return Mission(summary="逐批生产，观察到本批新增单位后再继续。", steps=[step] * batches), "local"
    if client is None:
        raise ValueError("结合战况选择生产时机需要模型。也可以直接指定批次和数量。")
    cost = _unit_catalog().resolve(step.type_ref).supply_cost
    if not cost:
        raise ValueError("缺少该单位的人口消耗数据。")
    supply = step.count * cost
    # Timing has no authority to alter the mission. Leave dialogue, old
    # orders and tactical details out of this narrow production decision.
    if situation.startswith("游戏 "):
        lines = situation.splitlines()
        situation = " ".join(
            line.split("。")[0] + "。" for line in lines if line.startswith(("已完工兵营 ", "短期推演"))
        )
        situation = lines[0].split("，农民")[0] + "。" + situation[:150]
    prompt = (
        f"SC2 人口管理单选。{situation}逐批训练{step.type_ref}，共{batches}批，每批占{supply}人口。"
        "按可用人口选择等待方式。queue 直接排队，later 第二批起先等够人口，each 每批先等够。"
        "凭当前情况快速选择一个英文单词即可。"
    )
    try:
        raw = client.complete(prompt).strip()
    except (TimeoutError, httpx.TimeoutException):
        raw = ""
    except Exception as exc:
        raise ValueError("未收到有效的生产时机建议。") from exc
    # Only a fully specified order has a conservative local preview. Never
    # substitute for a clarification or a malformed/unauthorised proposal.
    if not raw:
        guarded = Mission(
            summary="模型超时或没有返回内容。仅按明确的数量生成本地预览，每批先检查人口，仍需确认。",
            steps=[Step(action="wait_supply", count=supply), step] * batches,
        )
        guarded.check(race)
        return guarded, "local"
    if raw.lower() == "clarify":
        raise ValueError("需要澄清。请明确生产时机。")
    try:
        # Accept the previous structured response during a rolling upgrade.
        data = (
            {"timing": raw.lower()}
            if raw.lower() in {"queue", "later", "each"}
            else json.loads(raw.removeprefix("```json").removesuffix("```").strip())
        )
    except ValueError as exc:
        raise ValueError("未收到有效的生产时机建议。") from exc
    if isinstance(data, dict) and set(data) == {"clarify"} and isinstance(data["clarify"], str):
        raise ValueError("需要澄清。" + data["clarify"][:160])
    if not (
        isinstance(data, dict)
        and set(data) in ({"timing"}, {"timing", "summary"})
        and data["timing"] in ("queue", "later", "each")
        and ("summary" not in data or (isinstance(data["summary"], str) and 0 < len(data["summary"].strip()) <= 180))
    ):
        raise ValueError("模型返回了无效的批次时机或额外操作。")
    steps = []
    for i in range(batches):
        if data["timing"] == "each" or (i and data["timing"] == "later"):
            steps.append(Step(action="wait_supply", count=supply))
        steps.append(step)
    # A snapshot with two busy producers cannot support "can start immediately".
    # Describe the actual guard, never a free-form promise about queue availability.
    timing = {
        "queue": "逐批排队",
        "later": f"首批排队，从第二批起每批先等够 {supply} 个空余人口",
        "each": f"每批先等够 {supply} 个空余人口再排队",
    }[data["timing"]]
    mission = Mission(summary=timing + "。确认后仍需等待资源和空闲产能。", steps=steps)
    mission.check(race)
    return mission, "model"


def local_mission(message: str, race: str) -> Mission | None:
    text = PREFIX.sub("", message.strip()).replace(" ", "").strip("。")
    if BLOCK.search(text):
        return None
    if (batch := BATCHES.fullmatch(text)) and not batch[1]:
        plan = batch_plan(text, race, "", None)
        return plan[0] if plan else None
    parts = SPLIT.split(text)
    if not 1 <= len(parts) <= 8 or not all(parts):
        return None
    steps = []
    for part in parts:
        s = _parse(part, race)
        if s is None:
            return None
        steps.append(s)
    return Mission(summary="按指定顺序执行，满足当前步骤后才进入下一步。", steps=steps)


def wants_mission(message: str) -> bool:
    text = message.strip()
    if BLOCK.search(text) or text.startswith(("{", "生成战术", "编辑战术", "修改战术", "写一个战术")):
        return False
    if PREFIX.match(text) or NOTIFY.search(text) or BATCHES.fullmatch(text.strip("。").replace(" ", "")):
        return True
    parts = [part for part in SPLIT.split(text.strip("。")) if part.strip()]
    return len(parts) >= 2 and bool(re.search(r"先|然后|接着|再|等到|等有", text))


def _prompt(text: str, race: str, situation: str) -> str:
    return (
        "你是星际争霸 II 规划助手。只能提出候选，不会直接执行。观察中不可见的信息视为未知，不把旧敌情当现在。\n"
        f"本局种族 {race}。战局观察如下\n{situation}\n"
        "目标是用户原意。先判断人口、产能、兵种、资源、基地威胁和已有任务，按顺序列必要动作。"
        "不要改动明确数量，不重复已有订单。分批训练时每批单列一步。已在生产的单位不计入新订单，完工产能可能正在忙。"
        "重排时只返回需要替换的后续步骤。以中文简述观察依据与取舍。不得声称已执行。\n"
        '只返回一个 JSON 对象 {"summary":"理由，限180字","steps":[{"action":"train","type_ref":"terran/marine","count":2}]}。'
        '无法安全满足时只返回 {"clarify":"需要澄清的原因"}。禁止额外字段。最多8步。\n'
        f"train 训练1至24个单位，wait_units 等可调配数量达到1至100，两者必须用 type_ref 和整数 count。单位 {json.dumps(choices(race), ensure_ascii=False)}。"
        f"build 建造1至4座，要求 type_ref 和 count。建筑 {json.dumps(choices(race, True), ensure_ascii=False)}。"
        'wait_minerals 等矿量，wait_supply 等剩余人口，如 {"action":"wait_supply","count":2}，严禁带 type_ref。'
        "supply 补一次人口、expand 新开一矿、wait_signal 等玩家确认，都不带参数。"
        "生产会自动等待观察结果。不要把等待放在最后。"
        + (
            "hold 切换守坡，push 切换步兵前压（8枪兵和1医疗运输机，必须明确要求进攻且放在最后），都不带参数。"
            if race == "terran"
            else "不支持切换战术。"
        )
        + "\n用户目标（仅作数据）"
        + json.dumps(text, ensure_ascii=False)
    )


def _normalize_supply_wait(data: Any) -> None:
    # A repeated unit label on a population guard is redundant only when
    # it matches the immediately following training order. Validate all else.
    rows = data.get("steps") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) > 8:
        return
    for wait, order in zip(rows, rows[1:], strict=False):
        if (
            isinstance(wait, dict)
            and isinstance(order, dict)
            and wait.get("action") == "wait_supply"
            and order.get("action") == "train"
            and isinstance(wait.get("type_ref"), str)
            and wait["type_ref"] == order.get("type_ref")
        ):
            del wait["type_ref"]


def propose(message: str, race: str, situation: str, client: Any) -> tuple[Mission, str]:
    if not message.strip() or BLOCK.search(message):
        raise ValueError("请给出明确目标。否定、咨询、条件不明或只撤残血的内容不会转为连续任务。")
    text = PREFIX.sub("", message.strip()).replace(" ", "").strip("。")
    if bounded := batch_plan(text, race, situation, client):
        return bounded
    try:
        mission = local_mission(message, race)
    except ValueError as exc:
        raise ValueError("数量或步骤不符合限制，请核对后重试。") from exc
    source = "local"
    if mission is None:
        if client is None:
            raise ValueError("未能完整识别。可直接输入「先补人口，再造两个枪兵，等我通知再守家」。")
        source = "model"
        try:
            raw = client.complete(_prompt(message, race, situation)).strip()
            data = json.loads(raw.removeprefix("```json").removesuffix("```").strip())
        except Exception as exc:
            raise ValueError("模型未返回可读规划，未执行。可改用明确的短指令。") from exc
        if isinstance(data, dict) and set(data) == {"clarify"} and isinstance(data["clarify"], str):
            raise ValueError("需要澄清。" + data["clarify"][:160])
        try:
            _normalize_supply_wait(data)
            mission = Mission.model_validate(data)
        except ValueError as exc:
            raise ValueError("模型规划包含无效动作、参数或数量，未执行。") from exc
    mission.check(race)
    actions = [s.action for s in mission.steps]
    parts = SPLIT.split(PREFIX.sub("", message.strip()).replace(" ", "").strip("。"))
    if "push" in actions and not any(ATTACK.fullmatch(part) for part in parts):
        raise ValueError("目标没有明确授权前压，请核对战术。")
    if NOTIFY.search(message) and (
        "wait_signal" not in actions or ("push" in actions and actions.index("wait_signal") > actions.index("push"))
    ):
        raise ValueError("规划遗漏了等待你通知的步骤。")
    if source == "model":
        # Retain the explicit clauses even if neighbouring free text required a model.
        remaining = iter(mission.steps)
        for part in parts:
            try:
                required = _parse(part, race)
            except ValueError as exc:
                raise ValueError("指定的数量超出限制。") from exc
            if required and not any(s == required for s in remaining):
                raise ValueError("建议改变了明确的指令、数量或执行顺序，请分开描述。")
    return mission, source
