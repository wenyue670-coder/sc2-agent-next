"""One bounded strategic proposal per match. Inference never holds the game lock."""

from threading import Lock
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import FastAPI

from api.live_payload import state_payload
from api.posture import Receipt
from api.providers import LiveProviders
from core.player_control import failure, request_session
from planning import combined, contingency, recovery
from planning.arbitration import REASONS, resolve
from planning.campaign import DECISION_AGE, LIFETIME, ROUTES, basis, options, parse, prompt, recommend, valid
from planning.horizon import investment_prompt, skip_reason


def install_campaign(app: FastAPI, p: LiveProviders, client: Any) -> None:
    lock = Lock()
    busy = Lock()
    pending: dict[str, Any] = {}

    def recover_preview(state: dict[str, Any], local: bool, start: float) -> dict[str, Any]:
        b = state["campaign"]
        r = b.get("recovery")
        if not r or not r["open"]:
            return failure("当前没有等待重整的波次。")
        mode = None
        source = "rules"
        if not local:
            try:
                classify = getattr(client, "complete_campaign", None) or client.complete
                raw = classify(recovery.question(b))
                code = raw.strip().upper() if isinstance(raw, str) else ""
                if code in r["choices"]:
                    mode = code
                    source = "model"
                else:
                    source = "invalid"
            except Exception:
                source = "offline"
        current = state_payload(p)
        draft = dict(
            episode=r["id"],
            mode=mode or r["rule"],
            at=b["now"],
            session_id=state["session_id"],
            revision=state["control_revision"],
            identity=b["identity"],
            generation=b["generation"],
            counter=b["counter"],
        )
        live_board = current.get("campaign") or {}
        current_recovery = live_board.get("recovery") or {}
        suggested = mode
        if current_recovery.get("open") and (
            live_board.get("counter") != draft["counter"] or draft["mode"] not in current_recovery["choices"]
        ):
            mode = None
            source = "change"
            draft.update(counter=live_board["counter"], mode=current_recovery["rule"])
        if monotonic() - start > recovery.MAX_AGE or not recovery.valid(current, draft):
            return dict(ok=False, status="stale", suggested=mode, error="已换波、遇袭或情报发生变化，本次不接管。")
        live = current["campaign"]["recovery"]
        if not mode:
            draft["mode"] = live["rule"]
        ticket = uuid4().hex
        with lock:
            pending.update(ticket=ticket, draft=draft, start=start)
        label = recovery.LABELS[draft["mode"]]
        origin = "模型" if mode else "本地"
        return dict(
            ok=True,
            status="preview",
            ticket=ticket,
            mode=draft["mode"],
            suggested=suggested,
            arbitration=source,
            live_rule=live["rule"],
            episode=r["id"],
            generation=b["generation"],
            at=b["now"],
            max_age=recovery.MAX_AGE,
            counter=draft["counter"],
            reply=f"{origin}重整建议 · {label}。仅本波有效，最长 75 秒，遇袭优先回防。",
        )

    def prepare_preview(state: dict[str, Any], local: bool, start: float, arms: bool) -> dict[str, Any]:
        b = state["campaign"]
        source = "rules"
        answer = None
        route = None
        if not local:
            try:
                classify = getattr(client, "complete_campaign", None) or client.complete
                raw = classify(combined.question(b) if arms else contingency.prompt(b))
                if arms:
                    route, answer = combined.parse(raw) or (None, None)
                else:
                    answer = raw.strip().upper() if isinstance(raw, str) else ""
                source = "model" if answer in contingency.MODES else "invalid"
            except Exception:
                source = "offline"
        current = state_payload(p)
        draft = dict(
            session_id=state["session_id"],
            revision=state["control_revision"],
            at=b["now"],
            identity=b["identity"],
            generation=b["generation"],
            counter=b["counter"],
            policy=answer if source == "model" else contingency.recommend(b),
        )
        if arms:
            draft.update(
                route=route or combined.recommend(b),
                detection=b["arsenal"]["detection"],
                source=source,
                intel=list(b["species"]),
            )
        reason = "wall_timeout" if monotonic() - start > contingency.MAX_AGE else contingency.rejection(current, draft)
        if reason:
            return dict(ok=False, status="stale", error="战况已变化，保留现场指挥。", suggested=answer, reason=reason)
        live = contingency.recommend(current["campaign"])
        if source != "model":
            draft["policy"] = live
            if arms:
                draft["route"] = combined.recommend(current["campaign"])
                if b["arsenal"]["fixed"]:
                    draft.update(policy="L", source="steady")
        if arms:
            draft["route"], draft["policy"] = combined.authorized(
                b["arsenal"].get("role", ""),
                draft["source"],
                draft["route"],
                draft["policy"],
                combined.recommend(current["campaign"]),
                live,
            )
        ticket = uuid4().hex
        with lock:
            pending.update(ticket=ticket, draft=draft, start=start)
        mode = draft["policy"]
        origin = "模型" if source == "model" else "本地"
        return dict(
            ok=True,
            status="preview",
            ticket=ticket,
            policy=mode,
            route=draft.get("route"),
            suggested=answer,
            arbitration=source,
            live_rule=live,
            generation=b["generation"],
            counter=b["counter"],
            at=b["now"],
            max_age=contingency.MAX_AGE,
            reply=(f"{combined.ROUTES[draft['route']]}，启用自动生产和支援。" if arms else "")
            + f"{origin}预案 · {contingency.MODES[mode]}。确认后最多 {combined.DURATION if arms else contingency.DURATION} 游戏秒。",
        )

    def propose(
        local: bool, dynamic: bool = False, recover: bool = False, prepare: bool = False, arms: bool = False
    ) -> dict[str, Any]:
        state = state_payload(p)
        sid = request_session.get()
        b = state.get("campaign") or {}
        if not sid or state.get("session_id") != sid or not b.get("available") or state.get("result"):
            return failure("需要正在运行的自适应人族持续进攻、自动运营和安全的生产基地。")
        if (not dynamic and not local and client is None) or p.runtime_command_handler is None:
            return failure("需要连接模型和实时对局。")
        if not busy.acquire(blocking=False):
            return failure("上一次判断还在进行。")
        try:
            with lock:
                pending.clear()
            start = monotonic()
            if prepare:
                return prepare_preview(state, local, start, arms)
            if recover:
                return recover_preview(state, local, start)
            skip = skip_reason(b) if dynamic else None
            use_model = not local and not skip
            source = "rules" if local else skip or "model"
            if dynamic and use_model and client is None:
                use_model = False
                source = "offline"
            try:
                if use_model:
                    classify = getattr(client, "complete_campaign", None) or client.complete
                    question = investment_prompt(b) if dynamic else prompt(b)
                    answer = classify(question)
                else:
                    answer = " ".join(recommend(b))
            except Exception:
                if not dynamic:
                    return failure("模型暂不可用，维持当前安排。")
                answer = None
                source = "offline"
            choice = parse(answer, b)
            if not choice and not dynamic:
                return {
                    **failure("模型方案或依据无效，维持当前安排。"),
                    "reason": "invalid" if str(answer or "").strip() else "empty",
                }
            draft = dict(
                session_id=sid,
                revision=state["control_revision"],
                at=b["now"],
                identity=b["identity"],
                generation=b["generation"],
                counter=b["counter"],
                answer=" ".join(choice or ()),
            )
            current = state_payload(p)
            expired = monotonic() - start > DECISION_AGE
            info: dict[str, Any] = {}
            prefix = ""
            if dynamic:
                live = current.get("campaign") or {}
                if not (
                    live.get("available")
                    and current.get("session_id") == sid
                    and current.get("control_revision") == draft["revision"]
                    and live["identity"] == b["identity"]
                    and live["generation"] == b["generation"]
                    and current.get("running") is not False
                    and not current.get("result")
                ):
                    return {**failure("对局、控制权或警戒状态变化，未下达新方案。"), "status": "stale"}
                suggested = list(choice) if use_model and choice else None
                if not choice:
                    if source != "offline":
                        source = "invalid" if str(answer or "").strip() else "empty"
                elif expired or not valid(current, draft):
                    source = "timeout" if expired else "change"
                    choice = None
                b = live
                if not use_model or source != "model":
                    choice = None
                choice, reason = resolve(b, choice, source)
                info = dict(
                    arbitration=reason,
                    source=source,
                    live_rule=list(resolve(b, None, "rules")[0][:2]),
                    suggested=suggested,
                )
                prefix = REASONS[reason]
                if source != "model":
                    # Only a newly computed local choice can start a fresh clock.
                    start = monotonic()
                    draft.update(at=b["now"], counter=b["counter"])
                draft.update(answer=" ".join(choice), arbitrated=True)
            if (not dynamic and expired) or not choice or not valid(current, draft):
                return {**failure("战况已变化或回复过期，请重新判断。"), "status": "stale"}
            if choice == ("KEEP",):
                return dict(ok=True, status="keep", reply="维持当前安排，原有期限不延长。")
            route, eco, evidence = choice
            active = b.get("plan")
            if active and (active["route"], active["economy"]) == (route, eco):
                return dict(
                    ok=True,
                    status="keep",
                    route=route,
                    economy=eco,
                    evidence=evidence,
                    reply=prefix + "方案与当前路线相同，维持原有执行期限。",
                    **info,
                )
            ticket = uuid4().hex
            with lock:
                pending.update(ticket=ticket, draft=draft, start=start)
            return dict(
                ok=True,
                status="preview",
                ticket=ticket,
                at=draft["at"],
                generation=b["generation"],
                counter=current["campaign"]["counter"],
                max_age=DECISION_AGE,
                route=route,
                economy=eco,
                evidence=evidence,
                **info,
                reply=prefix + f"采样时{basis(b)[evidence]}。未来{LIFETIME}秒，{ROUTES[route]}。{options(b)[1][eco]}。"
                "随敌军调整混编，遇袭暂停新增投资。替换和取消均保留已提交订单。",
            )
        finally:
            busy.release()

    @app.post("/api/campaign/preview")
    def preview() -> dict[str, Any]:
        return propose(False)

    @app.post("/api/campaign/local")
    def local_preview() -> dict[str, Any]:
        return propose(True)

    @app.post("/api/campaign/arbitrate")
    def arbitrate(
        use_model: bool = True, recover: bool = False, prepare: bool = False, arms: bool = False
    ) -> dict[str, Any]:
        if (recover and prepare) or (arms and not prepare):
            return failure("一次只能选择一种评估。")
        return propose(not use_model, True, recover, prepare, arms)

    @app.post("/api/campaign/apply")
    def apply(receipt: Receipt) -> dict[str, Any]:
        sid = request_session.get()
        with lock:
            if not sid or pending.get("ticket") != receipt.ticket or pending["draft"]["session_id"] != sid:
                return failure("投资凭据已使用或无效。")
            draft, start = pending["draft"], pending["start"]
            pending.clear()
        check, limit = (recovery.valid, recovery.MAX_AGE) if "episode" in draft else (valid, DECISION_AGE)
        if "policy" in draft:
            check, limit = contingency.valid, contingency.MAX_AGE
        current = state_payload(p)
        if "policy" in draft:
            stale = "wall_timeout" if monotonic() - start > limit else contingency.rejection(current, draft)
            if stale:
                return {**failure("方案过期或战况变化，未调整。"), "status": "stale", "reason": stale}
        if not p.runtime_command_handler or monotonic() - start > limit or not check(current, draft):
            return failure("方案过期或战况变化，未调整。")
        return p.runtime_command_handler({**draft, "op": "campaign"})

    @app.post("/api/campaign/cancel")
    def cancel(receipt: Receipt) -> dict[str, Any]:
        if not p.runtime_command_handler or not request_session.get():
            return failure("对局已结束。")
        return p.runtime_command_handler(dict(op="campaign", session_id=request_session.get(), cancel=receipt.ticket))
