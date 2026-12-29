"""Normalize player wording and check the scope and lifetime of a permission."""

import re


def norm(s):
    return re.sub("[^a-z0-9一-鿿]", "", s.lower())


# arb26.py L24
def evidence(t):
    s = norm(t)
    if re.search("不用再?等|不再等|别再?等|无需等|不必等|不是等", s) and re.search(
        "立即|现在|立刻|马上|一个任务|一件事", s
    ):
        return "0"
    bits = []
    if re.search("(侦察|探|摸|看|查|绕).{0,4}(完|结束|收工|回来|一圈后)", s) or (
        "先" in s and ("回来再" in s or "侦察后" in s)
    ):
        bits.append("1")
    if re.search("二矿|分矿", s) and re.search("稳|安全|平安|脱险|站住|守住了", s):
        bits.append("2")
    if re.search("矿工|采矿|农民|工人|矿农", s) and re.search("稳|安全|平安|脱险|保住了", s):
        bits.append("3")
    if re.search("信号|口令|听令|我.{0,5}(喊|开口|点头|下令|发话|通知|说|哨|叫|令)", s):
        bits.append("4")
    if re.search("埋伏|伏兵|蹲人|埋人", s):
        bits.append("5")
    if not bits:
        return "?"
    sep = "|" if re.search("或|任一|任意|随便一个|二选一", s) else ""
    return sep.join(bits)


# arb26.py L54
def eligible(tok, events, version, now, ttl=6):

    def valid(d):
        x = events.get(d)
        return bool(x and x[0] and (x[1] == version) and (now - x[2] >= 0) and (d in "14" or now - x[2] <= ttl))

    c = tok[2:]
    if c == "0":
        return True
    if "|" in c:
        return any(valid(d) for d in c.split("|"))
    return all(valid(d) for d in c)
