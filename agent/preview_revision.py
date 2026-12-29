"""A patch belongs to one preview. Never implicitly roll back an applied task or delete a saved plan."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .directive_parser import interpret
from .local_preview import Route
from .task_router import CLAUSES, RELATION, TEAM, Part, Plan, split
from .turn_plan import current_plan
from .verb_model import predict


@dataclass(frozen=True)
class Review:
    plan: Plan
    carried: tuple[str, ...] = ()
    retired: tuple[str, ...] = ()
    evidence: str = ""
    predicted: tuple[str, ...] = ()

    def input(self, row):
        return dict(row, say=self.evidence) if self.evidence else row


def quick(op, reason, mode="direct"):
    return Review(Plan(Route(mode, reason, [op])))


def clarify():
    return quick(["clarify"], "ambiguous_patch")


GROUP = r"(?:甲|乙|丙|丁)(?:小队|队)?|主力|主队"
STOP = r"撤回|撤掉|撤销|收回|取消|作废|划掉|不要了|不算|算了|别动|别改|不用了"
LEAD = r"(?:只|仅|把|刚才|上句|刚刚|我说的|上一句|上条|那个|这次|先|就|的|关于|对|之前){0,6}"
ITEM = r"(?:的|这条|那条|这一条|那一条|上句|指令|提议|临时|安排|修改|调整|改动|部分|任务|草案|刚才|这项|那项|先|就|给我|了|吧){0,6}"
CUT = re.compile(rf"{LEAD}(?:{STOP}){LEAD}({GROUP}){ITEM}$|{LEAD}({GROUP}){ITEM}(?:{STOP})(?:了|吧)?$")
REST = re.compile(r"(?:其余|其他|剩下)(?:的|队伍)?(?:都)?(?:照旧|不变|保留|继续|按原样|照办|别改|别动|按刚才的)")
KEEP = re.compile(
    rf"(?:保留|留下|继续|维持)?({GROUP})(?:的)?(?:任务|那条|指令|安排)?(?:照旧|不变|保留|继续|照办|照原样|别动|按刚才的|仍然照旧)"
)
RISK = re.compile(
    r"[?？“”‘’「」:：]|听说|转述|队友|弹幕|他说|她说|朋友说|如果|假设|假如|要是|除非|等我|我没说|别撤|不要撤|取消不了|不用撤|不是让|别取消|不能|能否|行吗|先问|会不会|之前生效"
)
SEPARATE = re.compile(
    r"(?:不再|先不|先别|不|别|不要|不用)(?:更换|切换|切|换|改)(?:全局)?(?:原|当前|长期)?(?:方案|计划|战略)(?:了|吧)?|(?:全局|原来|当前|长期)?(?:方案|战略|原计划)(?:照旧|别换|不变|别动)"
)
SKIP_CLAUSE = re.compile(r"(?:算了|哦不|不对|啊不|说错了|等下|等等|口误)")


REVOKE = r"(?:收回|撤回|取消|撤销|撤掉|划掉|作废)"
KINDS = {
    "接管": ("take", ""),
    "控制权": ("take", ""),
    "交还": ("give", ""),
    "临时任务": ("temp", ""),
    "临时调整": ("temp", ""),
    "临时安排": ("temp", ""),
    "侦察": ("temp", "探"),
    "探路": ("temp", "探"),
    "守家": ("temp", "家"),
    "保护工人": ("temp", "工"),
    "护工": ("temp", "工"),
    "守二矿": ("temp", "矿"),
    "施压": ("temp", "压"),
    "待命": ("temp", "停"),
    "生产": ("temp", "产"),
    "采矿": ("temp", "采"),
}
TYPED = rf"({GROUP})(?:的)?(?:手动)?({'|'.join(KINDS)})(?:提议|安排|那条|任务)?"
PAIR = rf"({GROUP})(?:和|跟|、|及)({GROUP})(?:的)?(?:这|那)?(?:两条|两项|两队|两个任务|两条指令|安排|指令)?(?:都|一起|一并)?"
RESUME = re.compile(rf"({GROUP})(?:接着|继续|还是|仍然)?按(?:上条|刚才|上句|原来)的(?:去|做|来|办|执行)?")
STILL_MINE = re.compile(rf"我(?:还是|仍然|继续)(?:要|自己|来)?(?:带|管|接管|指挥)({GROUP})")


def scope_match(pattern, piece):
    return re.fullmatch(LEAD + REVOKE + LEAD + pattern, piece) or re.fullmatch(
        LEAD + pattern + r"(?:先|就)?" + REVOKE + r"(?:了|吧)?", piece
    )


def matches_task(part, kind):
    verb, action = KINDS[kind]
    return bool(part and part.op and part.op[0] == verb and (not action or part.op[2] == action))


def from_ops(row, parts, carried=(), retired=(), reason="scoped_patch"):
    if not parts:
        return Review(Plan(Route("direct", reason, [["abort"]])), (), tuple(retired))
    if len(parts) > 6 or len({p.team for p in parts}) != len(parts):
        return clarify()
    # Only source-bound carried deadlines can be included in the parser's evidence.
    anchors = [p.duration for p in parts if p.team in carried and p.duration]
    evidence = "，".join([row["say"], *anchors]) if anchors else ""
    known = [p.op for p in parts if p.op]
    if known and interpret(dict(row, say=evidence or row["say"]), known)["status"] != "review":
        return clarify()
    mode = "partial" if len(known) < len(parts) else "direct"
    return Review(Plan(Route(mode, reason, known), tuple(parts)), tuple(carried), tuple(retired), evidence)


def committed_parts(ops):
    if not ops or any(op[0] not in {"take", "give", "temp"} or op[1] == "选中" for op in ops):
        return ()
    return tuple(Part("", op[1], op[3] if op[0] == "temp" else "", op) for op in ops)


def standalone(row, phrases, *, with_sibling=False):
    if not phrases:
        return ()
    content = "，".join(phrases)
    q = dict(row, say=content, draft="", previous=[])
    # The input to split is normalized only for explicit new assignments, never for a pronoun.
    result = split(q, phrases, with_sibling=with_sibling)
    if result:
        return result.parts
    if len(phrases) != 1:
        return ()
    clause = phrases[0]
    if RELATION.search(clause) or len(TEAM.findall(clause)) != 1:
        return ()
    # A single explicit handover can be validated without importing the previous draft.
    d = current_plan(q)
    if d.route.mode == "direct" and d.route.reason == "ownership":
        return committed_parts(d.route.ops)
    return ()


def change(row, prior):
    text = row["say"].strip()
    if len(text) > 180 or row.get("selected") or RISK.search(text):
        return
    clauses = [p.strip() for p in CLAUSES.split(text) if p.strip()]
    if not clauses or len(clauses) > 8:
        return
    if any(
        x in text for x in ["已生效", "长期任务", "永久", "删掉", "删除", "已经在做", "正在执行", "历史版本", "回滚"]
    ):
        return
    # With no proposal to withdraw, "别动" can mean a pause or an unchanged role.
    if (
        not prior
        and not row.get("draft")
        and not row.get("previous")
        and "别动" in text
        and not re.search("撤回|作废|收回|撤销|不算", text)
    ):
        return
    previous = {p.team: p for p in prior}
    removed = set()
    retained = set()
    added = []
    rest = False
    plan_veto = False
    revise = False
    for piece in clauses:
        if SKIP_CLAUSE.fullmatch(piece):
            revise = True
            continue
        if REST.fullmatch(piece):
            rest = True
            continue
        if m := scope_match(PAIR, piece):
            teams = {m[1][0], m[2][0]}
            if len(teams) != 2 or not teams.issubset(previous):
                return clarify()
            removed.update(teams)
            continue
        if m := scope_match(TYPED, piece):
            team = m[1][0]
            if not matches_task(previous.get(team), m[2]):
                return clarify()
            removed.add(team)
            continue
        if prior and (m := RESUME.fullmatch(piece)):
            retained.add(m[1][0])
            continue
        if prior and (m := STILL_MINE.fullmatch(piece)):
            if not matches_task(previous.get(m[1][0]), "接管"):
                return clarify()
            retained.add(m[1][0])
            continue
        if m := KEEP.fullmatch(piece):
            retained.add(m[1][0])
            continue
        if m := CUT.fullmatch(piece):
            removed.add((m[1] or m[2])[0])
            continue
        if SEPARATE.fullmatch(piece):
            plan_veto = True
            continue
        names = [k for k in row.get("plans", []) if k and k in piece and k != row.get("current")]
        if len(names) == 1 and re.fullmatch(
            r"(?:那个|先|换|切)?"
            + re.escape(names[0])
            + r"(?:那句|那条|那个|的事)?(?:就|先)?(?:算了|不换了|作废|不切了|不要了|别切了|撤回|不考虑了|划掉)(?:吧|了)?",
            piece,
        ):
            plan_veto = True
            continue
        added.append(re.sub(r"^(?:另外|再加上|另加|加一条|新加|再加|同时|换成|改成|改为|再派|再让|外加)", "", piece))
    if not removed and not plan_veto and not (prior and (retained or rest) and added):
        return
    if removed & retained:
        return clarify()
    if any(k not in row.get("roles", {}) for k in removed | retained):
        return clarify()
    if not prior and removed and not added:
        return clarify()
    if not prior and removed and not (revise or row.get("draft") or row.get("previous")):
        return clarify()
    if not prior and retained and not added:
        return
    # Last-minute retraction within the current sentence cancels that clause only.
    if revise and removed and added:
        kept = []
        for piece in added:
            mentions = TEAM.findall(piece)
            if len(mentions) == 1 and mentions[0][0] in removed:
                if not standalone(row, [piece]):
                    return clarify()
            else:
                kept.append(piece)
        added = kept
    fresh = standalone(row, added, with_sibling=bool(set(previous) - removed))
    if added and not fresh:
        return None if not prior and not removed else clarify()
    inserted = {p.team for p in fresh}
    if inserted & retained or removed & inserted:
        return clarify()
    if previous and (removed | retained) - set(previous):
        return clarify()
    if removed and not prior and not revise:
        return clarify()
    if not prior and retained and not plan_veto:
        return
    if previous and not removed and not plan_veto and not fresh:
        return
    # Overlapping tasks require an explicit replacement. Never drop the other scopes silently.
    if set(previous) & inserted and not re.search("改成|替换|换成|改为|改让", text):
        return clarify()
    preserved = [p for team, p in previous.items() if team not in removed | inserted]
    retired = sorted(removed | (inserted & set(previous))) + (["切换提议"] if plan_veto else [])
    if not fresh and not preserved and not retired:
        return
    return from_ops(row, [*preserved, *fresh], [p.team for p in preserved], retired)


def discourse(row):
    text = row["say"].strip()
    if len(text) > 105:
        return
    s = re.sub(r"[\s。！!~～]+", "", text)
    if not s:
        return
    if (
        re.search(r"念来|念的|读的|照着念|复述|原话|发的|照读", s)
        and re.search(r"弹幕|别人|队友|群友|朋友|他发|她发", s)
        and not re.search("现在|决定|那就|还是换|照办|执行|同意|真要|确认|照做|不过|但是|还是要", s)
    ):
        return quick(["ask"], "reported_only")
    if (
        re.search(r"我(?:只|就|只是)?(?:想)?问", s)
        and re.search(r"[？?]$|想问问$|优点|缺点|利弊", s)
        and not re.search("还是换|定了|现在|那就|照做|照办|直接|确认|转述|这就|然后|我问完", s)
    ):
        return quick(["ask"], "explicit_question")
    if RISK.search(text):
        return
    if (
        re.fullmatch(
            r"(?:那就|那|你|就|直接|随便|自己|照|按|着|它|这个|那个|看着|看|这么|这么着|来|办|整|弄|做|走|呗|吧|了){1,9}",
            s,
        )
        and not row.get("draft")
        and not row.get("previous")
        and re.search("你看着|按它|照它|那个|这么", s)
    ):
        return quick(["clarify"], "missing_reference")
    if (
        row.get("draft")
        and re.fullmatch(
            r"(?:嗯+|好|妥|对|没错|行|就是|确实|这回|这次|终于|你|听明白|听懂|理解对|理解的对|这个|这么个|这|意思|理解|的|了|啊|，|,){1,14}",
            s,
        )
        and re.search("就是.{0,4}意思|理解对了|听明白了", s)
    ):
        return quick(["confirm"], "draft_feedback")
    if (
        row.get("selected")
        and not TEAM.search(s)
        and re.fullmatch(
            r"(?:交还|交|还)给你(?:了|吧)?[，,]?(?:就|只)?(?:刚刚|刚)?(?:选中|框|圈|点)的?(?:这|那)?(?:俩|两只|几个|几个兵|两辆|两人|些)",
            s,
        )
    ):
        return quick(["give", "选中"], "selected_return")
    if re.fullmatch(
        r"(?:主力|[甲乙]队?)(?:这边|这摊|这队)?(?:我管不来|我顾不上|我不管|我忙不过来)(?:了)?[，,](?:交还|还|交)给你(?:了|吧)?",
        s,
    ) and s[0] in row.get("human", []):
        return quick(["give", s[0]], "handback")
    if (
        re.fullmatch(
            r"(?:主力|[甲乙]队?)(?:的)?(?:微操|操作|控制权|指挥权)我(?:接手|来|接|管)(?:了|吧)?(?:[，,](?:旁的|别的|其他|其余)(?:都)?(?:不管|不动|照旧))?",
            s,
        )
        and not row.get("selected")
        and s[0] in row.get("roles", {})
    ):
        return quick(["take", s[0]], "exclusive_control")
    plans = [p for p in row.get("plans", []) if p and p in s]
    if len(plans) == 1 and plans[0] != row.get("current"):
        n = plans[0]
        # A speaker's decision preamble is not a duration on the operation.
        m = re.fullmatch(
            r"(?:(?:这回|这次|现在|这下|这把)?(?:我|咱们?)?(?:定了|决定了|确定了|拍板了|想好了)[，,]?)?((?:现在|马上|直接|就)?(?:切|换|改用|启用)(?:换到|到|成)?"
            + re.escape(n)
            + r")(?:[，,](?:这次|这回|咱们?|就)?(?:不折腾|不再改|不变|不改|定了)(?:了)?)?",
            s,
        )
        if m and (row.get("previous") or re.search("这回|这次|不折腾|拍板了", s)):
            return replace(quick(["run", n], "explicit_decision", "provisional"), evidence=m[1])
        if re.fullmatch(
            r"(?:我)?(?:刚刚?|刚才)?(?:嘴比脑子快|说岔了|说错了|口误)?[，,]?"
            + re.escape(n)
            + r"(?:那句|这条|提议|这句)(?:整个|直接|就)?(?:划掉|作废|收回|不算|撤回)",
            s,
        ):
            return quick(["abort"], "withdraw_proposal")


def route_review(row, prior=(), *, use_model=True):
    review = change(row, prior) or discourse(row) or Review(current_plan(row))
    if not review.plan.holes or not use_model:
        return review
    updated = []
    classified = []
    for part in review.plan.parts:
        label = predict(part.text) if not part.op else None
        if label:
            classified.append(part.team)
            part = replace(part, op=["temp", part.team, label, part.duration])
        updated.append(part)
    if not classified:
        return review
    candidate = from_ops(row, updated, review.carried, review.retired, "local_verbs")
    return replace(candidate, predicted=tuple(classified))
