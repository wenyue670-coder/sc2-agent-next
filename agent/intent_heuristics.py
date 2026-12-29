"""意图分类的启发式：纯函数，与 LLM/技能库无关。

这些函数原来长在 IntentRouter 里，和技能选择、提示词、LLM 调用混在一个 670 行的类中，
唯一验证方式是间接测试。它们是纯的（输入文本，输出布尔/回复串），所以搬出来：
改一条规则不需要再动路由器主体。判断顺序在 router.route 里生效，由 agent 测试守着。
"""

from __future__ import annotations

NEGATIONS = ("别", "不要", "不用", "不想", "不准", "不许", "不必", "无需", "没必要", "先不", "暂时不", "甭", "勿")

# A negation governs the clause it lives in, not the whole message: "别磨蹭，前压"
# means "stop dawdling, push", so the 前压 clause is a plain order.  The old 4-character
# window missed negations longer than the window ("不用给我造医疗艇" -> prefix 用给我造).
CLAUSE_DELIMITERS = "，。！？；、,.!?;:：\n"


def clause_prefix(text: str, index: int) -> str:
    """Text from the nearest clause delimiter (exclusive) up to ``index``."""
    start = 0
    for position in range(index - 1, -1, -1):
        if text[position] in CLAUSE_DELIMITERS:
            start = position + 1
            break
    return text[start:index]


def first_clause(text: str) -> str:
    """The text before the first clause delimiter."""
    for position, char in enumerate(text):
        if char in CLAUSE_DELIMITERS:
            return text[:position]
    return text


def first_clause_has_negation(text: str) -> bool:
    """True when the opening clause contains a negation (used for semantic LLM picks)."""
    head = first_clause(text)
    return any(negation in head for negation in NEGATIONS)


def looks_like_command(text: str) -> bool:
    """Heuristic: does this look like an SC2 control/flow command rather than chat?"""
    hints = (
        "前压",
        "守家",
        "防守",
        "撤退",
        "后撤",
        "回家",
        "暂停",
        "恢复",
        "补兵",
        "补人",
        "开矿",
        "扩张",
        "造",
        "出",
        "研究",
        "升级",
        "生成战术",
        "编辑战术",
        "应用战术",
        "启用",
        "切换",
        "换成",
        "把",
        "改成",
        "设为",
        "调到",
        "调整",
        "attach",
        "detach",
        "pause",
        "resume",
        "refill",
        "侦察",
        "侦查",
        "探路",
        "看看",
        "一波",
        "all in",
    )
    return any(k in text for k in hints)


def is_situation_report(text: str) -> bool:
    """Descriptions of current game state should be treated as chat/advice."""
    if any(
        k in text
        for k in (
            "生成战术",
            "编辑战术",
            "应用战术",
            "前压",
            "守家",
            "撤退",
            "暂停",
            "恢复",
            "补兵",
            "开矿",
            "扩张",
            "造",
            "train",
            "refill",
            "侦查",
            "探路",
            "看看",
        )
    ):
        return False
    return any(
        k in text
        for k in (
            "来了",
            "没有兵",
            "没兵",
            "对面",
            "敌人",
            "侦察兵",
            "被打了",
            "进攻了",
            "打过来了",
            "情况",
            "战况",
        )
    )


def is_strategy_question(text: str) -> bool:
    """Strategy/advice questions should never be turned into flow patches."""
    if "?" not in text and "？" not in text:
        return False
    return any(
        k in text
        for k in (
            "策略",
            "建议",
            "怎么打",
            "怎么玩",
            "怎么做",
            "怎么办",
            "如何",
            "下一步",
            "继续",
            "天梯",
            "地图",
            "开局",
            "流程",
            "对战",
            "难打",
            "难图",
            "对手",
            "阵容",
            "克制",
            "运营",
            "打法",
            "战术",
            "看看",
            "还是",
        )
    )


def is_plain_chat(text: str) -> bool:
    """Decide whether a message is chat/strategy discussion instead of a flow command."""
    stripped = text.strip().lower()
    if stripped.startswith("{") or stripped.startswith("```"):
        return False
    if '"op"' in text or "'op'" in text:
        return False
    if any(
        k in text
        for k in (
            "你好",
            "您好",
            "hi",
            "hello",
            "嗨",
            "谢谢",
            "感谢",
            "再见",
            "拜拜",
            "天气",
            "笑话",
            "你是谁",
            "你叫什么",
            "介绍一下你自己",
        )
    ):
        return True
    if "?" in text or "？" in text:
        return True
    if any(
        k in text
        for k in (
            "策略",
            "建议",
            "怎么打",
            "怎么玩",
            "怎么做",
            "怎么办",
            "如何打",
            "如何玩",
            "如何",
            "下一步",
            "继续",
            "天梯",
            "地图",
            "开局",
            "流程",
            "对战",
            "难打",
            "难图",
            "对手",
            "阵容",
            "克制",
            "运营",
            "打法",
            "战术",
        )
    ):
        return True
    return not looks_like_command(text)


def is_negated(text: str, keyword: str) -> bool:
    """True when every occurrence of keyword is governed by a negation in its clause.

    Keywords that are themselves negative phrases (hold_ramp owns "别冲"、
    "别出门") are lexicalised and must keep working - the negation is the
    command, not a veto on it.
    """
    if any(neg in keyword for neg in NEGATIONS):
        return False
    index = text.find(keyword)
    if index == -1:
        return False
    while index != -1:
        prefix = clause_prefix(text, index)
        if not any(neg in prefix for neg in NEGATIONS):
            return False  # at least one plain occurrence: treat it as an order
        index = text.find(keyword, index + 1)
    return True
