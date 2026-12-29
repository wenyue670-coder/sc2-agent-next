"""Only explicit supported qualifiers may accompany a confirmed goal."""

import re

from planning.decision_context import ContextError
from planning.directive_evidence import evidence, norm

SIGNAL = re.compile(
    r"(?:(?:没(?:有)?|未经|没等到)我(?:的)?(?:亲自)?(?:点头|发话|下令|通知|开口|口令|信号|同意)(?:之前|以前)?|(?:在)?我(?:点头|发话|下令|开口)(?:之前|以前))(?:可|都|就|也|绝对)*(?:不准|不得|禁止|不许|别|不要|不能)(?:主动)?(?:向外|往外)?(?:进攻|出击|打出去|出兵|发起进攻|压出去|往外打)"
)
LOSS = re.compile(
    r"(?:尽量|能|尽可能|争取)?少(?:死(?:点|些)?人|死(?:点|些)?兵|损失(?:点|些)?(?:兵力|部队|兵|人)|伤亡|折(?:点|些)?兵)|(?:减少|降低|控制)(?:战损|伤亡|损失)"
)
COST = re.compile(r"(?:就|哪怕|宁可)?慢(?:点|些|一点|一些)(?:打|推进|进攻)?(?:我)?(?:也)?(?:认了|可以|没事|行|无所谓)?")
LIMIT = re.compile(r"等我|直到|除非|如果|一旦|不得|禁止|不许|不准|不能|先别|才(?:能|准|可)|之前|严禁|以后再")


def preference_only(text):
    s = norm(text)
    return bool(
        LOSS.search(s)
        and re.fullmatch(
            r"(?:这局|这把|这一把|咱们|我|希望|想要|请|你|只要|要求|就|能|都|也|点|了|啊|吧)*",
            COST.sub("", LOSS.sub("", s)),
        )
    )


def preference_span(fragment, text):
    tag, sep, raw = fragment.partition("|")
    if not sep or tag not in {"惜", "缓"}:
        return ""
    clean = norm(raw)
    # A soft preference must not swallow a deadline, command or ownership condition.
    if (
        not clean
        or raw not in text
        or "|" in raw
        or LIMIT.search(clean)
        or re.search(
            r"等|之前|攻|出击|打出去|出门|出兵|往外|别打|不打|不要打|开火|进军|冲锋|撤|停|接手|接管|手动|信号|允许|许可|我说|我喊|点头|下令|敌人|对方|工人|侦察|矿|基地|回家|守家|不得|绝不|不惜|无所谓|[0-9]|[一二两三四五六七八九十]+(?:秒|分|次|波|个|人|兵)",
            clean,
        )
        or (
            tag == "惜"
            and not re.search(
                "人|部队|军|兵|战损|损失|伤亡|伤害|死|牺牲|减员|家底|老本|血本|本钱|实力|元气|主力", clean
            )
        )
        or (
            tag == "惜"
            and re.search(r"家底|老本|血本|本钱|实力|元气|主力", clean)
            and (
                not re.search("省|留|保|耗|浪费|损|折|败|糟蹋|伤|拼光|消耗", clean)
                or re.search(
                    r"出|动用|动我|别动|禁止|不许|不得|牺牲掉|全押|管不了|不管|随便|侦|采|造|转移|防守|坚守|出动|去打|一定|绝不|\d|秒|分|时|个|只|半|成|次",
                    clean,
                )
            )
        )
        or (tag == "缓" and not re.search("慢|缓|迟|晚", clean))
    ):
        raise ContextError("软偏好无法核实，保留原限制。")
    return tag


def qualifiers(op, text):
    clean = norm(text)
    wait = SIGNAL.search(clean)
    low = LOSS.search(clean) is not None
    if any(x.startswith(("机|", "次|")) for x in op[2:]):
        from planning.directive_conditions import contract

        contract(op, text)
        op = [*op[:2], *(x for x in op[2:] if not x.startswith(("机|", "次|")))]
    if re.search(
        r"(?:每(?:隔)?|至少|最多|只限)?[0-9一二三四五六七八九十两半]+(?:秒|分钟|小时|次|波)|等到|等我|只有|假如|前提|除非|必须先|再出发",
        SIGNAL.sub("", clean),
    ):
        raise ContextError("明确的时间或条件需要对应的执行检查。")
    tags = [preference_span(v, text) for v in op[2:]]
    if "缓" in tags and "惜" not in tags and not low:
        raise ContextError("放慢节奏没有对应目标。")
    low = low or "惜" in tags
    remainder = text
    for t, raw in zip(tags, op[2:], strict=True):
        if t:
            remainder = remainder.replace(raw[2:], "")
    if preference_only(text) or ("惜" in tags and not norm(remainder)):
        raise ContextError("只有减少伤亡的偏好，仍缺少要执行的目标。")
    if wait and (evidence(wait.group()) != "4" or "压" in op[1]):
        raise ContextError("限令和攻击目标需要分开核实。")
    if wait and len(op) < 3:
        raise ContextError("缺少模型核对的条件。")
    confirmed = False
    for tag, fragment in zip(tags, op[2:], strict=True):
        if tag:
            continue
        s = norm(fragment)
        if not s or fragment not in text:
            raise ContextError("无法核对原话。")
        if wait and SIGNAL.fullmatch(s):
            confirmed = True
        elif low and (LOSS.fullmatch(s) or COST.fullmatch(s) or (LOSS.search(s) and not COST.sub("", LOSS.sub("", s)))):
            continue
        else:
            raise ContextError("开局约束还没有对应的执行检查，不能按无条件任务接收。")
    if bool(wait) != confirmed or LIMIT.search(SIGNAL.sub("", clean)):
        raise ContextError("开局限制未完整核验。")
    return {k: True for k, v in (("wait_signal", wait), ("low_loss", low)) if v}
