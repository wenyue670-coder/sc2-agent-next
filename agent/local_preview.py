"""Small confidence-gated intent router. It builds display candidates only."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .directive_parser import GOALS, interpret, no_preview
from .route_features import classify


@lru_cache(maxsize=1)
def weights() -> dict:
    return json.loads(Path(__file__).with_name("route_weights.json").read_text(encoding="utf8"))


@dataclass(frozen=True)
class Route:
    mode: str
    reason: str
    ops: list[list[str]]
    margin: float | None = None


WAIT = Route("wait", "uncertain", [])
FUTURE = re.compile(
    r"如果|假如|要是|先问|先听|先看情况|有空再|除非|等到|[再才]决定|还没定|等我|等.{0,10}再|晚点|回头|以后再|之前|之后|明天|到时|要看|暂缓|缓缓|下波|下一波|分钟后|秒后|生效|有机会再"
)
VOICE = re.compile(
    r"他说|她说|队友|有人说|朋友|人家说|刚说|复述|转述|举例|打个比方|引号|[“”‘’「」\"']|你说|开玩笑|原话"
)
FLIP = re.compile(r"不对|说反|算了|等等|啊不|反悔|后悔|改口|口误|说错|收回|作废|撤回|口头")
TIMED = re.compile(r"[1-9][0-9]{0,2}(?:秒钟?|分钟)|[一二三四五六七八九十两]+(?:秒钟?|分钟)|这波|这阵|警报期间")
CONSTRAINT = re.compile(
    r"等|再动|再打|才|只准|不许|不要|不准|不能|别|除非|之前|没.{0,7}不|如果|撤|亏|送|安全|先不|一旦"
)
LABELS = {v: k for k, v in GOALS.items()}
TOPICS = {
    "经": r"经济|后期|发育|多开矿|扩张|攒钱|攒矿|家底|采矿|矿转|多挣钱|赚钱|开分矿|铺矿|开矿|开二矿|矿开|有钱|钱袋|多吃矿",
    "守": r"守住|守家|护工|护矿|防守|看家|防偷|老家|保住.{0,3}(?:家|工人|农民)|保护.{0,4}(?:农民|工人|矿区)|后院|看紧|看牢",
    "侦": r"视野|开图|探路|侦察|侦查|探图|侦测|开眼|情报|摸清|地图|图.{0,3}黑|探清|对面.{0,8}(?:路数|在干嘛|在憋|动向)",
    "压": r"施压|骚扰|压制|干扰|前压|压上|压出去|给.{1,4}压力|找.{0,4}麻烦|打乱.{0,3}节奏|别让.{0,5}(?:安心|舒服|安稳|种田)|逼.{0,3}回防|压着打|消耗对面",
}
TASKS = {
    "家": r"守家|守主矿|回家防守",
    "矿": r"守二矿|守分矿|去二矿守|看住二矿",
    "工": r"护工|保(?:护)?农民|保(?:护)?工人",
    "探": r"探路|侦察|侦查|开视野",
    "停": r"待命|原地不动",
    "压": r"施压|前压|压上去",
}


def score(key: str, text: str, current: str = "", other: str = ""):
    model = weights()[key]
    label, gap = classify(model, key, text, current, other)
    return label, gap, gap >= model["threshold"]


def local(row: dict) -> Route:
    text = row["say"].strip()
    s = re.sub(r"[，,。.、！!？?；;：:\s~～…—]+", "", text)
    if not s or len(s) > 80:
        return WAIT

    def choose(mode, why, op, gap=None):
        view = interpret(row, [op])
        if view["status"] == "clarify":
            return WAIT
        if row.get("selected") and op[0] in {"take", "give"} and op[1] != "选中":
            return WAIT
        return Route(mode, why, [op], gap)

    if VOICE.search(text) or len(text) > 200 or "?" in text[:-1] or "？" in text[:-1]:
        return WAIT
    if not re.search("[?？]", text) and re.fullmatch(
        r"(?:嗯|好|行|是|对|好的|对的|没错|可以|确定|确认|是的|就是|对对|没问题|就这样|照办|就这么定了|你理解得对|是这个意思|就按这个|按刚才的|按你说的|按你刚才理解的那套|就是这个意思|没毛病|就这么办|理解正确){1,4}",
        s,
    ):
        if row.get("draft"):
            return choose("direct", "draft_reference", ["confirm"])
        return Route("direct", "no_reference", [["clarify"]])
    # A trailing unchanged team is not a second handover. Only peel explicit
    # preserve clauses, never infer ownership of an omitted unit.
    if len(row.get("roles", {})) and not FUTURE.search(s) and not VOICE.search(text):
        pieces = [a.strip() for a in re.split(r"[，,。；;！!]", text) if a.strip()]
        preserve = re.compile(
            r"(?:其他|其余|别的|剩下|其它|甲队?|乙队?|主力)(?:的|队伍)?(?:继续|还是)?(?:照旧|不变|别动|不动|保持原样|(?:由)?你(?:管|带|继续带)|让你管)"
        )
        if len(pieces) > 1 and not preserve.fullmatch(pieces[0]) and all(preserve.fullmatch(p) for p in pieces[1:]):
            s = re.sub(r"\s+", "", pieces[0])
    if (
        row.get("draft")
        and not re.search("[?？]", text)
        and re.fullmatch(
            r"(?:嗯|好|行|对|没错|可以)*(?:就|那就|直接)?按(?:你|咱|咱们)?(?:刚才|之前|刚刚)?(?:说|理解|列出|描述|拟)?的?(?:这|那|刚才这)(?:个|份|套|样)(?:来|办|理解|算|走|定|做)?[吧了]?",
            s,
        )
    ):
        return choose("direct", "draft_reference", ["confirm"])
    if (
        row.get("draft")
        and re.search("撤回|收回|作废|取消", s)
        and re.search("(?:草稿|预览|草案|提议|提案|这句|刚才那句)(?:吧|了|作废|撤回|取消)?$", s)
        and not re.search(
            "已生效|正在|上一次|之前那版|不要撤|别撤|不撤|别取消|不用取消|不要取消|没有|没说|[？?]|如果", text
        )
    ):
        return choose("direct", "explicit_withdrawal", ["abort"])
    if (
        not re.search(
            r"不算数吗|[?？]|吗$|么$|已生效|已经|上一次|上一版|恢复|之前那版|长期|正在|[取消撤]掉.{0,3}任务|刚才批",
            text,
        )
        and re.fullmatch(
            r"(?:啊|哎|等下|等等|那个|等一下|算了|先|刚才|刚刚|我|说的|前面|那句|这句|那条|这条|指令|提议|草案|刚才的|刚才那句|上句|就|刚|今天|方案|吧|啊|了|先不动|原样|不用了|当我没说|当没说|收回|撤回|不要了|不算|不作数|作废|别切|别换|不换|别改|不改|照旧|不动|原计划|保持原样|不变){1,10}",
            s,
        )
        and re.search(r"当我没说|当没说|收回|撤回|不算|不作数|作废|别切|别换|别改|不换|不改|算了", s)
    ):
        return choose("direct", "withdrawal", ["abort"])
    if (row.get("roles") or row.get("current") or row.get("plans")) and (
        re.search(
            r"[吗么][？?]?$|(?:会|能).{0,5}[？?]$|咋样[？?]?$|怎么样[？?]?$|会怎样[？?]?$|有啥区别[？?]?$|行不行[？?]?$|会不会.{0,10}[？?]$",
            text,
        )
        and not FLIP.search(s.removeprefix("等等"))
        and not re.search("还是换|决定|确认|真换|立马|现在就", s)
    ):
        return choose("direct", "question", ["ask"])
    if not row.get("current") and not row.get("roles") and not row.get("plans"):
        if re.search(
            r"[？?]|吗$|么$|问问|还是说|假如|要是|觉得.+怎样|你觉得|选中|接管|我自己|先别动|我来操作", text
        ) or FLIP.search(s):
            return WAIT
        goal, gap, ok = score("G", s)
        guess = LABELS[goal]
        matches = []
        for k, p in TOPICS.items():
            for m in re.finditer(p, s):
                prefix = s[max(0, m.start() - 4) : m.start()]
                if re.search(r"(?:别|不要|不打算|不用|不能|别急着|不想|先不|暂不|不准)$", prefix) and not re.search(
                    "断|停|落下", s[m.end() : m.end() + 3]
                ):
                    continue
                matches.append((m.start(), k))
        hits = list(dict.fromkeys(k for _, k in sorted(matches)))
        if len(hits) > 2 or (not hits and not ok) or (len(hits) == 1 and ok and guess != hits[0]):
            return WAIT
        if not hits:
            hits = [guess]
        if re.search("还是|换成|改成|只管|停止|暂停|交给我|撤回|命令|接管|框选|以后再说", s):
            return WAIT
        limits = [a.strip() for a in re.split("[，,。；;！!]", text) if a.strip() and CONSTRAINT.search(a)]
        if len(limits) > 4:
            return WAIT
        return choose("provisional", "strategy", ["open", "".join(hits), *limits], gap)
    if re.search(r"[？?]|[吗么]$|会不会|能不能|好不好|有没有|可不可以|行不行|建议|假设|你觉得", text) or FUTURE.search(
        s
    ):
        return WAIT
    current = row.get("current", "")
    names = [n for n in row.get("plans", []) if n and n in s]
    roles = [
        name
        for name in row.get("roles", {})
        if (name in s and not (name == "主" and "主力" not in s and "主队" not in s))
    ]
    if len(names) > 1 or len(roles) > 1:
        return WAIT
    if names and len(names) == 1 and names[0] != current:
        name = names[0]
        label, gap, ok = score("A", s, current, name)
        if re.fullmatch(
            r"(?:嗯|好|行)?(?:切|换|转|改|用|按)(?:成|到)?"
            + re.escape(name)
            + r"(?:就这样|就这么定|不再改了|不改了|别再改了)",
            s,
        ):
            return choose("provisional", "choice_lock", ["run", name], gap)
        if ok and not re.search(r"删除|待选|备选|考虑|保留|信号|通知|条件|先放|以后再说|再议", s):
            candidate = re.escape(name)
            if label == "no" and re.search(
                r"(?:别|不要|不|莫|甭)(?:换|改|用|切|转|批)(?:成|到)?(?:"
                + candidate
                + r")?[了吧啊]?$|当我没说$|当没说过$|不算数?$",
                s,
            ):
                return choose("provisional", "rejection_model", ["abort"], gap)
            if label == "yes" and re.search(
                r"(?:还是|最终|明确|真|确定|决定|直接|就|立刻|要|现在|立马|马上)(?:换|改|切|转|用|走|选|批|定)(?:成|到)?(?:"
                + candidate
                + r")?[啊吧了]?$",
                s,
            ):
                return choose("provisional", "intent_model", ["run", name], gap)
        if FLIP.search(s) or re.search(
            "撤|备选|删除|以后|不再|通知|再说|再议|考虑|先放|暂时|缓|再想|时机|条件|信号|不要动", s
        ):
            return WAIT
        if re.search(r"没|不|别|莫|甭|否", s):
            if (
                ok
                and label == "no"
                and re.fullmatch(
                    r"(?:先|暂时)?(?:不|别|不要)(?:切|改|换|转)(?:到|成)?" + re.escape(name) + "[了吧]?", s
                )
            ):
                return choose("direct", "negative_choice", ["abort"], gap)
            return WAIT
        if re.search(r"(切|换|启用|用|选|转|改|执行|批准|按|拍板|就定|确认)", s) and (label == "yes" or not ok):
            return choose("provisional", "named_change", ["run", name], gap)
        return WAIT
    if names or FLIP.search(s):
        return WAIT
    selected = bool(row.get("selected")) and bool(
        re.search(r"框|选中|选的|这几[只个名辆]|这[两三四五六七八九\d]+[个只名辆]", s)
    )
    if selected and roles:
        return WAIT
    team = "选中" if selected else (roles[0] if roles else None)
    if team and not re.search(
        r"别碰|没叫|没让|不准|先别|别给|不是|别接|不想|只问|控制权|不交|不用.{0,3}我|不接|不还|别动我", s
    ):
        take = bool(
            re.search(
                r"我(?:自己|亲自|手动|来|接管|操作|指挥|手操|控制|亲手)|归我|交给我|让我来|我拉|我管|我带|我拿|给我操作",
                s,
            )
        )
        give = bool(re.search(r"交还|还给你|还给电脑|给你管|你接着|交回|你继续带|你来控|交给电脑|交给你|恢复自动", s))
        if (
            not TIMED.search(s)
            and take != give
            and not re.search(r"直到|一会儿|一会|这次|暂时|等下|过会|我让|不是|先去|我叫|我说|[不别没莫]", s)
            and not any(re.search(p, s) for p in TASKS.values())
        ):
            return choose("direct", "ownership", ["take" if take else "give", team])
        times = TIMED.findall(text)
        tasks = [k for k, p in TASKS.items() if re.search(p, s)]
        if (
            len(tasks) == 1
            and len(times) == 1
            and not (take or give or selected)
            and not re.search("不|别|没|又|或者|再去|然后", s)
        ):
            return choose("provisional", "limited_task", ["temp", team, tasks[0], times[0]])
    if not team and not names and not re.search(r"甲|乙|主力|生效|操作|控制|接|动手|切|改|换|执行|暂时", s):
        label, gap, ok = score("D", s)
        if ok and label == "abort" and re.search("算了|作废|不算|收回|不要了", s):
            return choose("provisional", "withdrawal_model", ["abort"], gap)
    return WAIT


def reconcile(row: dict, route: Route, cloud: dict) -> dict:
    """Only a fresh, revalidated cloud result may replace a tentative view."""
    if route.mode != "provisional":
        return cloud
    prior = route.ops[0]
    if cloud["status"] == "clarify":
        return cloud
    for op in cloud["operations"]:
        if op[0] in {"give", "take", "cancel", "drop", "undo", "edit"} and op != prior:
            return no_preview("核对结果涉及新的控制权或长期变更，请明确范围。")
        if prior[0] == "temp" and op[0] in {"edit", "run", "open"}:
            return no_preview("临时调整不能变成长期任务。")
        if prior[0] == "abort" and op[0] in {"run", "later", "confirm"}:
            return no_preview("撤回与批准的理解有冲突，请明确最终选择。")
    return cloud
