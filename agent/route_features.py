"""Sparse character features shared by the offline trainer and the in-process router."""

import re
from math import sqrt


def features(task: str, text: str, current: str = "", other: str = "") -> dict[str, float]:
    if task == "A":
        if current:
            text = text.replace(current, "旧案")
        if other:
            text = text.replace(other, "新案")
    if task == "D":
        text = re.sub("主力|[甲乙丙]队?", "队", text)
    text = re.sub("[^a-z0-9一-鿿]", "", text.lower())
    wrapped = f"^{text}$"
    views = [("w", wrapped, 1.0)]
    if task in ("A", "D"):
        views.extend([("e", wrapped[-9:], 1.25), ("t", wrapped[-5:], 1.4)])
    if task == "A":
        polarity = re.sub("不要|不准|别|没|不|莫|甭", "否", text)
        polarity = re.sub("换成|换|切|改|选|用|上|走|按|转", "做", polarity)
        polarity = re.sub("算了|拉倒|作废|收回|撤回", "撤", polarity)
        polarity = re.sub("确认|确定|拍板|就|决定", "定", polarity)
        views.append(("p", re.sub("[^否做旧新撤定]", "", polarity)[-8:] + "$", 1.25))
    return {tag + s[i : i + n]: weight for tag, s, weight in views for n in (1, 2, 3, 4) for i in range(len(s) - n + 1)}


def classify(model: dict, task: str, text: str, current: str = "", other: str = "") -> tuple[str, float]:
    x = features(task, text, current, other)
    lex = model["weights"]
    active = [(v, lex[k]) for k, v in x.items() if k in lex]
    norm = sqrt(sum(v * v for v, _ in active)) or 1
    top = sorted(
        ((sum(v * row[i] for v, row in active) / norm, label) for i, label in enumerate(model["labels"])), reverse=True
    )
    return top[0][1], round(top[0][0] - top[1][0], 5)
