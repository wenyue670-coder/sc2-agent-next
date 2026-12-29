"""The model labels only the unresolved verb. Scope and lifetime stay bound to source clauses."""

from __future__ import annotations

import json

from .directive_parser import ACTIONS, SYSTEM, ParseError, decode, interpret, no_preview
from .task_router import Plan

ACTION_SYSTEM = (
    "你是中文即时战略游戏的意图分类器。输入每个字符串对应一条已单独定位的玩家原话。"
    "只判断这一条最可能的动作。按输入顺序给出一个 JSON 字符串数组，每条恰好一个单字。"
    "家=守住家或主矿，矿=守住分矿或二矿，工=保护工人，探=侦察开视野，压=骚扰施压牵制，"
    "停=待命休整，采=采矿，产=生产。允许日常口语。确实无法判断、含其他任务、反悔、条件、延后或控制权变动一律填问号。"
    '只允许上述单字或英文问号，例如 ["探","?"]。不要复述，不要解释。'
)


def task_prompt(decision: Plan):
    return json.dumps([p.text for p in decision.holes], ensure_ascii=False, separators=(",", ":")), ACTION_SYSTEM


def from_whole(decision, row, raw):
    """Even a second opinion cannot modify a local slot or expand scope."""
    candidates = decode(raw, [1])[1]
    stop = no_preview("上下文复核仍不能确定原分工和期限，保留原任务。")
    if len(candidates) != len(decision.parts):
        return stop
    for slot, op in zip(decision.parts, candidates, strict=True):
        if slot.op is not None:
            if slot.op != op:
                return stop
        elif len(op) != 4 or op[:2] != ["temp", slot.team] or op[3] != slot.duration or op[2] not in ACTIONS:
            return stop
    return interpret(row, candidates)


def complete(decision: Plan, row, ask):
    if not decision.holes:
        return decision.resolve(row, ask(*decision.prompt(row))), "full"
    raw = ask(*task_prompt(decision))
    if not isinstance(raw, str) or len(raw) > 256:
        raise ParseError("子任务回复无效。")
    try:
        labels = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ParseError("子任务分类无法读取。") from exc
    if (
        not isinstance(labels, list)
        or len(labels) != len(decision.holes)
        or not all(isinstance(s, str) and (s in ACTIONS or s == "?") for s in labels)
    ):
        return no_preview("动作标签异常，未形成草案。"), "rejected"
    if "?" in labels:
        prompt = json.dumps([row], ensure_ascii=False, separators=(",", ":"))
        return from_whole(decision, row, ask(prompt, SYSTEM)), "context"
    missing = iter(labels)
    ops = [p.op if p.op is not None else ["temp", p.team, next(missing), p.duration] for p in decision.parts]
    return interpret(row, ops), "actions"
