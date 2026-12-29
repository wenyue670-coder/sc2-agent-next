"""Read-only, short-lived previews. The model has no reference to the pipeline."""

from __future__ import annotations

import logging
from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from time import monotonic
from typing import Any
from uuid import uuid4

from agent.directive_parser import ParseError, infer, interpret, no_preview
from agent.local_preview import WAIT
from agent.preview_revision import committed_parts, route_review
from agent.task_router import Plan
from agent.turn_plan import complete
from api.directive_models import ConfirmInput, Entry, PollInput, PreviewInput, describe_effects
from api.independent_review import Independent, outcome
from api.live_payload import state_payload
from api.preview_workers import Cancellation, LatestWorkers, Superseded
from api.providers import LiveProviders
from core.directive_coordinator import translate
from core.review_dispatch import ReviewedDraft
from planning.decision_context import MAX_GAME_SECONDS, MAX_WALL_SECONDS, ContextError, DecisionContext


class PreviewBook:
    """One app, one current game. Supersede on arrival, never on model completion."""

    def __init__(self, providers: LiveProviders, model: Any, clock=monotonic, *, reviewer=Independent):
        self.reviewer = reviewer
        self.providers = providers
        self.model = model
        self.clock = clock
        self.lock = Lock()
        self.session = ""
        self.latest: Entry | None = None
        self.keys: OrderedDict[str, tuple[int, bool, bool, bool]] = OrderedDict()
        self.workers = LatestWorkers()
        self.watermark = 0

    def _capture(self, sid: str, body: PreviewInput) -> DecisionContext:
        context = DecisionContext.capture(state_payload(self.providers), tuple(body.selected))
        if sid != context.session:
            raise ContextError("对局发生变化，预览已失效。")
        return context

    def _valid(self, entry: Entry, context: DecisionContext) -> None:
        if self.latest is not entry or not entry.basis.is_current(context, self.clock() - entry.start):
            raise ContextError("预览已过期，或有更新的命令、选区或战况。")

    def _switch(self, sid: str):
        if self.session != sid:
            self.workers.clear_pending()
            self.session = sid
            self.latest = None
            self.watermark = 0
            self.keys.clear()

    def _remaining(self, entry: Entry) -> int:
        return max(0, int(1000 * (MAX_WALL_SECONDS - (self.clock() - entry.start))))

    def _read(self, entry: Entry) -> dict:
        data = entry.result or entry.interim
        if not data:
            raise ContextError("正在理解这条指令。")
        return dict(deepcopy(data), remaining_ms=self._remaining(entry))

    def discard(self, sid: str, turn: int) -> dict:
        with self.lock:
            if not sid or sid != state_payload(self.providers).get("session_id"):
                raise ContextError("对局发生变化。")
            self._switch(sid)
            if turn >= self.watermark:
                self.watermark = turn
                self.latest = None
                self.workers.clear_pending()
            return dict(ok=True, session_id=sid, through=turn, memory_write=False, can_dispatch=False)

    def poll(self, sid: str, ref: PollInput) -> dict:
        with self.lock:
            entry = self.latest
            if (
                not entry
                or entry.basis.session != sid
                or not entry.ticket
                or entry.ticket != ref.ticket
                or ref.turn != entry.request.turn
            ):
                raise ContextError("这条回复已失效。")
            try:
                self._valid(entry, self._capture(sid, entry.request))
            except ContextError:
                self.latest = None
                self.workers.clear_pending()
                raise
            return self._read(entry)

    def _pack(self, entry: Entry, view: dict, phase: str) -> dict:
        body, context = entry.request, entry.basis
        data = dict(
            **view,
            ok=True,
            session_id=context.session,
            source_turn=body.turn,
            basis=context.version,
            revision=context.revision,
            source_seq=context.seq,
            original=body.message,
            selected=list(context.selection),
            draft_id=uuid4().hex if phase == "final" and view["status"] == "review" else None,
            expires_at=context.game_time + MAX_GAME_SECONDS,
            remaining_ms=self._remaining(entry),
        )
        if entry.route:
            data.update(
                ticket=entry.ticket,
                phase=phase,
                route=entry.route.mode,
                reason=entry.route.reason,
                verification=entry.verification,
                unresolved=[p.text for p in entry.parts if not p.op] if phase == "partial" or entry.held else [],
                checks=[
                    dict(team=p.team, state="held" if i in entry.held else "verified" if p.op else "pending")
                    for i, p in enumerate(entry.parts)
                ]
                if phase != "final" or entry.held or view["status"] == "review"
                else [],
                carried=list(entry.review.carried) if entry.review else [],
                retired=list(entry.review.retired) if entry.review else [],
                local_labels=list(entry.review.predicted) if entry.review else [],
                corrected=bool(
                    phase == "final"
                    and entry.interim
                    and entry.route.mode == "provisional"
                    and (view["operations"] != entry.interim["operations"] or view["status"] != entry.interim["status"])
                ),
            )
        if (
            self.providers.directive_commit_handler is not None
            and phase == "final"
            and entry.ticket
            and not entry.held
            and data["draft_id"]
            and not data["issues"]
        ):
            try:
                translate(data, context.game_time)
            except ContextError as exc:
                data["blocked_reason"] = str(exc)
            else:
                data["can_confirm"] = True
        return data

    def take_review(self, sid: str, token: ConfirmInput) -> ReviewedDraft:
        with self.lock:
            entry = self.latest
            if not entry or not entry.result or entry.held or not entry.result.get("can_confirm"):
                raise ContextError("当前没有可确认的完整任务。")
            data = entry.result
            if (
                data.get("draft_id") != token.draft_id
                or data["source_turn"] != token.turn
                or data["selected"] != token.selected
                or data["session_id"] != sid
            ):
                raise ContextError("本局草案、轮次或选区不匹配。")
            self._valid(entry, self._capture(sid, entry.request))
            # Consume before handoff. A timeout must never resubmit implicitly.
            self.latest = None
            return ReviewedDraft(entry.basis, entry.start, deepcopy(data))

    def preview(
        self,
        sid: str,
        key: str,
        body: PreviewInput,
        *,
        revision: bool = False,
        check: bool = False,
        async_mode: bool = False,
    ) -> dict:
        if not key or len(key) > 128 or not sid:
            raise ContextError("缺少有效的对局或请求编号。")
        signature = (body.turn, revision, check, async_mode)
        if (revision or check) and not body.draft_id:
            raise ContextError("调整预览需要指定上一份草案。")
        with self.lock:
            context = self._capture(sid, body)
            self._switch(sid)
            old = self.latest
            if key in self.keys:
                if not old or old.request != body or self.keys[key] != signature:
                    raise ContextError("请求编号已被使用或已失效。")
                self._valid(old, context)
                return self._read(old)
            if body.turn <= self.watermark:
                raise ContextError("已收到更新的指令。")
            # A new async turn retires older tickets even if its draft reference proves invalid.
            if async_mode:
                self.watermark = body.turn
                self.workers.clear_pending()
            prior = ()
            draft = ""
            previous: tuple[str, ...] = ()
            if body.draft_id:
                if not old or not old.result or old.result.get("draft_id") != body.draft_id:
                    if async_mode:
                        self.latest = None
                    raise ContextError("没有可引用的当前预览。")
                try:
                    self._valid(old, context)
                except ContextError:
                    if async_mode:
                        self.latest = None
                    raise
                if old.result["status"] != "review":
                    raise ContextError("这份草案不能继续确认。")
                prior = committed_parts(old.result["operations"])
                draft = old.request.message
                previous = (*old.previous, old.request.message)[-2:]
            elif (
                async_mode
                and old
                and old.ticket
                and old.interim
                and (not old.result or old.held)
                and old.basis.is_current(context, self.clock() - old.start)
            ):
                previous = (*old.previous, old.request.message)[-2:]
                prior = old.parts
            self.workers.clear_pending()
            self.watermark = body.turn
            entry = Entry(
                body.model_copy(deep=True), context, self.clock(), previous, ticket=uuid4().hex if async_mode else ""
            )
            self.latest = entry
            self.keys[key] = signature
            while len(self.keys) > 512:
                self.keys.popitem(last=False)
            if check and old and old.result:
                # A local check echoes the immutable draft. It cannot restart its timers.
                entry.basis = old.basis
                entry.start = old.start
                self._valid(entry, context)
                entry.result = deepcopy(old.result)
                entry.result.update(
                    status="checked",
                    draft_id=None,
                    checked_id=body.draft_id,
                    source_turn=body.turn,
                    remaining_ms=max(0, int(1000 * (MAX_WALL_SECONDS - (self.clock() - entry.start)))),
                )
                entry.result.pop("ticket", None)
                entry.result.pop("can_confirm", None)
                return deepcopy(entry.result)
        # A pending utterance supplies linguistic context only. It is never an approvable draft.
        row = context.model_input(body.message, draft, previous)
        if not async_mode:
            return self._complete(entry, row, old)
        try:
            entry.review = route_review(row, prior)
            entry.decision = entry.review.plan
            entry.parts = entry.decision.parts
        except Exception:
            if prior:
                raise ContextError("未能核对旧任务，请重新说明范围。") from None
            entry.decision = Plan(WAIT)
        if entry.review and entry.review.carried:
            if not old or not prior:
                raise ContextError("原草案已失效。")
            entry.start, entry.basis = old.start, old.basis
            context = entry.basis
        evidence = entry.review.input(row) if entry.review else row
        route = entry.route = entry.decision.route
        if route.mode == "direct":
            return self._complete(entry, row, old)
        phase = "waiting" if route.mode == "wait" else route.mode
        if phase in {"partial", "provisional"}:
            view = interpret(evidence, route.ops)
        else:
            view = dict(no_preview(""), status="pending", summary=[], issues=[])
        if phase == "partial":
            # Do not claim that unresolved teams keep their current assignments.
            pending = {p.team for p in entry.decision.holes}
            view["preserve"] = [name for name in view["preserve"] if name not in pending]
            view["status"] = "partial"
        view["effects"] = describe_effects(context, view)

        def finish(signal: Cancellation):
            try:
                with self.lock:
                    self._valid(entry, self._capture(sid, body))
                self._complete(entry, row, old, signal)
            except ContextError:
                # Reject a stale job even if the snapshot later looks similar again.
                with self.lock:
                    if self.latest is entry:
                        self.latest = None

        with self.lock:
            self._valid(entry, self._capture(sid, body))
            entry.interim = self._pack(entry, view, phase)
            try:
                self.workers.submit(finish)
            except RuntimeError:
                self.latest = None
                raise ContextError("预览队列暂不可用，原任务保持不变。") from None
            return self._read(entry)

    def _verify_parts(self, entry, evidence, signal):
        sid = entry.basis.session

        def publish(parts, index, ok):
            with self.lock:
                self._valid(entry, self._capture(sid, entry.request))
                entry.parts = parts
                if not ok:
                    entry.held = (*entry.held, index)
                view = outcome(evidence, parts, final=False)
                view["effects"] = []
                if all(p.op for p in parts):
                    return
                entry.interim = self._pack(entry, view, "partial")

        review = self.reviewer(self.model, entry.parts, publish)
        checked = review.request(signal, lambda: self._remaining(entry) / 1000)
        return outcome(evidence, checked, final=True)

    def _complete(self, entry: Entry, row: dict, old: Entry | None, signal: Cancellation | None = None) -> dict:
        body, context, route = entry.request, entry.basis, entry.route
        sid = context.session
        draft = row.get("draft")
        # Never hold a pipeline mutex or this lock across model I/O.
        try:
            evidence = entry.review.input(row) if entry.review else row
            if route and route.mode == "direct":
                view = interpret(evidence, route.ops)
            elif (
                entry.decision
                and signal
                and (
                    len(entry.decision.holes) > 1
                    or (entry.decision.holes and entry.review and (entry.review.carried or entry.review.predicted))
                )
            ):
                entry.verification = "independent"
                view = self._verify_parts(entry, evidence, signal)
            elif entry.decision and signal:

                def ask(prompt, system):
                    with self.lock:
                        self._valid(entry, self._capture(sid, body))
                    return signal.request(self.model, prompt, system, self._remaining(entry) / 1000)

                view, entry.verification = complete(entry.decision, row, ask)
                if route and route.reason == "explicit_decision" and view["operations"] == route.ops:
                    view = interpret(evidence, route.ops)
            else:
                view = interpret(row, infer(self.model, row))
            # A unit-only reference may never silently grow into a team-level change.
            if (
                body.selected
                and view["status"] == "review"
                and any(op[0] in {"take", "give"} and op[1] != "选中" for op in view["operations"])
            ):
                view = no_preview("当前有单独选区。请核对要接管或交还选中的单位，还是整队。")
        except Superseded:
            raise
        except ParseError as exc:
            view = no_preview(str(exc))
        except Exception as exc:
            # Model exceptions may contain private prompts. Log only the route and exception class.
            mode = route.mode if route else "preview"
            logging.getLogger(__name__).warning("Directive preview failed (%s): %s", mode, type(exc).__name__)
            view = no_preview("指挥预览暂时不可用，保留现有分工。")
        with self.lock:
            current = self._capture(sid, body)
            self._valid(entry, current)
            if entry.decision and entry.decision.holes and view["status"] == "clarify" and not entry.held:
                entry.held = tuple(i for i, p in enumerate(entry.parts) if not p.op)
                if any(p.op for p in entry.parts):
                    view = outcome(evidence, entry.parts, final=True)
            view["effects"] = describe_effects(context, view)
            if view["status"] == "acknowledged":
                if not old or not old.result or not draft:
                    view = no_preview("没有可引用的预览。")
                else:
                    entry.basis = context = old.basis
                    entry.start = old.start
                    self._valid(entry, current)
                    view["summary"] += old.result["summary"]
                    for name in ("scope", "preserve", "constraints", "effects"):
                        view[name] = deepcopy(old.result[name])
                    view["acknowledges"] = body.draft_id
            if entry.parts and view["status"] == "review":
                entry.parts = committed_parts(view["operations"])
            entry.result = self._pack(entry, view, "final")
            return deepcopy(entry.result)
