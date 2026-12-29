"""Small sparse character classifier for time-bounded verbs only. No model runtime dependencies."""

import json
import re
from collections import defaultdict
from functools import lru_cache
from math import sqrt
from pathlib import Path

from .task_router import ACTIONS_TEXT, DURATION

KNOWN = "家矿工探压停采产"
UNCLEAR = re.compile(
    r"取消|撤回|收回|作废|永远|一直|长期|之前|以后|一直|结束|完了|改成|不|没|别|交还|接手|接管|手操|我来|我带|等我|我说|切换|收到|再说|如果|直到|假如|之后|说完|然后|你觉得|也要|同样|才|最好|是不是|或|(?:分钟|秒|这波)后|[?？:“”]"
)


def normalize(text):
    s = re.sub(r"[^一-鿿a-z0-9]", "", text.lower())
    s = DURATION.sub("", s)
    s = re.sub(r"(?:甲|乙|丙|丁)(?:小队|队)?|主力部队|主力|主队|这队|那队|另一队|这个队", "", s)
    return re.sub(r"^(?:麻烦|请|你|帮咱|替我|让|去|先|给我|给咱|帮我|就|立刻|赶紧|马上|现在){1,5}", "", s).rstrip(
        "哈吧呀啦呗啊喽了"
    )


def feat(text):
    w = normalize(text)
    return {w[i : i + n] for n in (1, 2, 3) for i in range(len(w) - n + 1)}


def score(text, table):
    fs = feat(text)
    votes: defaultdict[str, float] = defaultdict(float)
    covered = set()
    total = sum({1: 1.0, 2: 2.0, 3: 1.5}[len(k)] for k in fs)
    for k in sorted(fs):
        if k not in table:
            continue
        weight = (1.0, 2.0, 1.5)[len(k) - 1]
        covered.add(k)
        for label, evidence in table[k].items():
            votes[label] += weight * evidence
    if not votes or not total:
        return "疑", 0.0
    ranked = sorted(votes.items(), key=lambda x: (-x[1], x[0]))
    label, best = ranked[0]
    next_best = ranked[1][1] if len(ranked) > 1 else 0
    gap = (best - next_best) / sqrt(total)
    if not any(len(k) >= 2 for k in covered):
        gap *= 0.38
    return label, round(gap, 5)


@lru_cache(maxsize=1)
def model():
    return json.loads(Path(__file__).with_name("verb_evidence.json").read_text(encoding="utf8"))


def predict(text):
    if UNCLEAR.search(text):
        return None
    m = model()
    label, gap = score(text, m["features"])
    threshold = m["thresholds"].get(label)
    if threshold is None or gap < threshold:
        return None
    # Competing explicit actions must go back for separate verification.
    if any(k != label and re.search(p, text) for k, p in ACTIONS_TEXT.items()):
        return None
    return label
