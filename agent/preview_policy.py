"""Post-router display budget. Downgrade ambiguous readings only, never invent an operation."""

import re

from .local_preview import Route, local

REPORTED = re.compile(
    r"建议|听说|说过|弹幕|引述|念.{0,3}的|原句|学.{0,2}说|读到|有人|发的|据说|听到|提过|转告|讨论|假设|打比方"
)
PRIORITIES = re.compile(
    r"有空|顺手|尽量别|抽空|有余力|第一|第二|首要|其次|顺带|顺便|兼顾|为主|为辅|另外|最重要|同时|而且|还得|还要|不光|一边|也要|再想|之后|主要"
)
SWITCHBACK = re.compile(r"说错|说反|口误|啊不|不对|反悔|推翻|讲错|刚说|别急|等等|又想|想了想|改主意|还没说完")
NEG = re.compile(r"不是不|并非不|不是没|不能不|没有不|别不|不用不|不是说|并没|没让|不代表")
BOUNDARY = re.compile(r"[，,。；;！!、\n]+")


def routed(row: dict) -> Route:
    candidate = local(row)
    if candidate.mode == "wait":
        return candidate
    text = row["say"]

    def hold(reason):
        return Route("wait", reason, [])

    if REPORTED.search(text) or NEG.search(text):
        return hold("indirect_or_negated")
    op = candidate.ops[0]
    pieces = [p for p in BOUNDARY.split(text) if p.strip()]
    # Do not expose a partial interpretation of a compound objective as a complete draft.
    if op[0] == "open" and (
        len(pieces) > 2
        or PRIORITIES.search(text)
        or len(op[1]) > 1
        or re.search(r"一旦|假如|倘若|如果|要是|除非|等我|才准|再去|[没不].{1,8}[不别]", text)
    ):
        return hold("multi_goal_or_condition")
    if op[0] in {"abort", "run", "confirm"}:
        if any(text.count(name) > 1 for name in row.get("plans", []) if name):
            return hold("repeated_alternative")
        if SWITCHBACK.search(text) or (len(pieces) > 1 and candidate.reason in {"rejection_model", "withdrawal_model"}):
            return hold("mixed_intent")
    if op[0] in {"take", "give", "temp"} and (
        SWITCHBACK.search(text)
        or re.search(r"能否|我想问|要不|行吗|真要|还是|只要|之前|以后|还没|直到|接下来|等.+再|假如|一旦", text)
    ):
        return hold("uncertain_control")
    return candidate
