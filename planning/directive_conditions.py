"""Link each opening qualifier to the cited action and player wording."""

import re
from typing import TypedDict

from planning.decision_context import ContextError
from planning.directive_evidence import norm

TOKENS = {
    "机": re.compile(r"有空(?:就|了再|了)?|有余力(?:就|再)?|抽空|腾出手(?:来)?(?:就|再)?|忙得过来(?:就)?"),
    "次": re.compile(r"顺手|顺便|顺带|捎带"),
}
LOSS_WORDS = re.compile(
    r"(?:尽量|尽可能)?(?:别|不要|少|减少|降低|控制).{0,9}(?:伤亡|战损|折兵|送兵|死兵|折点兵|损失|家底|老本|本钱|送人头)"
)
ACTION = {
    "压": "压|打扰|打击|进攻|骚扰|出击|添堵|找.{0,5}麻烦|烦烦|干扰",
    "侦": "侦|探|摸|底细|情报|看.{0,5}对面|视野",
    "经": "经济|挖矿|攒钱|采矿|发展",
    "守": "守|保护|看家|照应",
}


class OpeningTerm(TypedDict):
    flag: str
    goal: str
    word: str


class OpeningContract(TypedDict):
    order: str
    primary: str
    terms: list[OpeningTerm]


class ValidatedOpening(OpeningContract):
    low_loss: bool
    wait_signal: bool


def contract(op: list[str], text: str) -> OpeningContract:
    if len(op) < 2 or op[0] != "open" or not op[1] or any(c not in ACTION for c in op[1]):
        raise ContextError("缺少明确任务。")
    goals = op[1]
    terms: list[OpeningTerm] = []
    for a in op[2:]:
        if a[:2] not in ("机|", "次|"):
            continue
        parts = a.split("|")
        if len(parts) != 3:
            raise ContextError("附带条件的格式不完整。")
        flag, goal, word = parts
        if goal not in {"侦", "压"} or goal not in goals or not TOKENS[flag].fullmatch(word) or text.count(word) != 1:
            raise ContextError("条件或任务对象无法核实。")
        if (flag == "次" or len(goals) > 1) and goal == goals[0]:
            raise ContextError("附带任务没有明确的主任务。")
        tail = re.split(r"[，,。；;！!]", text.split(word, 1)[1])[0]
        if not re.search(ACTION[goal], tail) or re.search("不要|别|禁止|不准|不许|不能", tail):
            raise ContextError("条件和目标的作用范围不一致。")
        if terms:
            raise ContextError("多段嵌套条件需要确认。")
        terms.append(OpeningTerm(flag=flag, goal=goal, word=word))
    if terms and (len(goals) > 2 or (len(goals) > 1 and goals[0] == "压")):
        raise ContextError("复合目标关系尚不明确。")
    for flag, p in TOKENS.items():
        if p.findall(text) != [v["word"] for v in terms if v["flag"] == flag]:
            raise ContextError("尚有未核验的附带条件。")
    return OpeningContract(order=goals, primary=goals[0], terms=terms)


def validate_open(op: list[str], text: str) -> ValidatedOpening:
    from planning.command_limits import SIGNAL, qualifiers

    if not isinstance(op, list) or not all(isinstance(x, str) and 0 < len(x) <= 120 for x in op):
        raise ContextError("无效操作。")
    spec = contract(op, text)
    if re.search(
        r"要是|假如|如果|会不会|先别|等我|只问|随便问|[吗？?]|别人说|他(?:们)?说|转述|接管|手动|不是不|当我没说|再说|暂时|算了|取消|撤回|先不|不想|别去|别再|别主动|一旦|不能|(?:绝对|千万)别|[0-9]|[一二三四五六七八九十两半]+(?:座|矿|人|兵|秒|分钟|波|成|个)",
        SIGNAL.sub("", text),
    ):
        raise ContextError("疑问、临时改口或硬限制不能当成常驻授权。")
    flags = qualifiers(op, text)
    if LOSS_WORDS.search(text) and not flags.get("low_loss"):
        raise ContextError("漏掉了保全要求。")
    if re.search("尽量别|尽可能别|尽量不要", text) and not any(
        q.startswith("惜|") and re.search("尽量别|尽可能别|尽量不要", q) for q in op[2:]
    ):
        raise ContextError("尚未支持这条风险偏好。")
    for item in op[2:]:
        if item.startswith("惜|") and not re.search(
            r"少|减少|降低|控制|保全|避免|节省|尽量留|别|不要|不想", norm(item[2:])
        ):
            raise ContextError("不可从孤立名词推断偏好。")
    return ValidatedOpening(**spec, low_loss=bool(flags.get("low_loss")), wait_signal=bool(flags.get("wait_signal")))
