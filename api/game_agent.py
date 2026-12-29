"""In-process composition root. No HTTP routes are installed and no model has the apply capability."""

from __future__ import annotations

import re
from collections import OrderedDict
from copy import deepcopy
from threading import RLock
from time import monotonic
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from agent.mission_planner import local_mission
from api.combined_review import CombinedReview
from api.directives import PollInput, PreviewBook, PreviewInput
from api.providers import LiveProviders
from core.directive_coordinator import DirectiveCoordinator, translate
from planning.decision_context import ContextError, DecisionContext
from planning.mission import Mission
from runtime.permit_view import PermitView


def production(text: str, race: str) -> Mission | None:
    """Recognize complete production clauses only. Never splice unknown clauses into a mission."""
    if race != "terran" or not re.search(r"枪兵|陆战队员|机枪兵", text):
        return None
    try:
        result = local_mission(text, race)
        if not result:
            return None
        result.check(race)
    except ValueError:
        return None
    if [s.action for s in result.steps] not in (["train"], ["train", "hold"], ["train", "wait_signal", "hold"]):
        return None
    if result.steps[0].type_ref != "terran/marine":
        return None
    return result


class Confirmation(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    session_id: str = Field(min_length=1)
    draft_id: str = Field(min_length=32, max_length=32)
    source_turn: int = Field(gt=0)
    basis: int = Field(ge=0)
    selected: list[str]


def reference(view):
    return {k: deepcopy(view[k]) for k in Confirmation.model_fields}


class GameAgent:
    """One owner per pipeline, matching the real single-game command stream.

    propose/poll return copies. Only confirm consumes a server-held, final draft.
    Calls requiring a model run in the existing P2.7 asynchronous workers.
    """

    def __init__(self, pipeline, model, clock=monotonic):
        self.p = pipeline
        self.clock = clock
        self.serial = RLock()
        self.coordinator = DirectiveCoordinator(pipeline)
        self.sid = pipeline.control.session_id
        self.book = PreviewBook(
            LiveProviders(live_state_provider=pipeline.state_provider), model, clock=clock, reviewer=CombinedReview
        )
        self._mission = None
        self._consumed = OrderedDict()
        self._last_turn = 0
        with pipeline._mutex:
            if pipeline.directive_permit is not None:
                raise ContextError("本局已经存在 Agent。")
            if (
                pipeline.control.directives is None
                or pipeline.control.receipts is None
                or pipeline.config.race != "terran"
            ):
                raise ContextError("需要启用持续指挥和回执的独立人族管线。")
            gate = PermitView(self.sid)
            for team, refs in self.coordinator.store.bindings.items():
                gate.bind(team, refs)
            pipeline.directive_permit = gate

    def _same_game(self):
        if (
            self.sid != self.p.control.session_id
            or self.p.port is None
            or self.p.port.last_result
            or self.coordinator.observer is not self.p.control.directives
            or self.p.port is not self.coordinator.port
            or self.p.control.receipts is not self.coordinator.receipts
            or self.p.control.receipts.epoch != self.coordinator.epoch
        ):
            raise ContextError("对局已切换或结束。")

    def _context(self, selected=()):
        self._same_game()
        ctx = DecisionContext.capture(self.p.state_provider() or {}, tuple(selected))
        if ctx.session != self.sid:
            raise ContextError("对局快照已失效。")
        return ctx

    def _decorate(self, response):
        data = deepcopy(response)
        data["confirmation"] = None
        if data.get("draft_id") and data.get("phase") == "final" and data["status"] == "review":
            try:
                if data.get("kind") != "production":
                    changes = translate(data, 0)
                    for item in changes:
                        if item["cmd"] == "insert":
                            item["seconds_from_confirmation"] = item.pop("until")
                    data["changes"] = changes
            except ContextError as exc:
                data["blocked_reason"] = str(exc)
            else:
                data["confirmation"] = reference(data)
        return data

    def propose(self, text, *, turn, selected=(), draft_id=None):
        body = PreviewInput(turn=turn, message=text, selected=list(selected), draft_id=draft_id)
        with self.serial:
            ctx = self._context(body.selected)
            if turn <= self._last_turn:
                raise ContextError("旧轮次不再有效。")
            self._last_turn = turn
            self._mission = None
            mission = production(body.message, self.p.config.race)
            if mission is not None:
                self.book.discard(self.sid, turn)
                if body.selected or draft_id:
                    raise ContextError("生产任务需要单独确认，不能隐式替代草案中的部分任务。")
                draft = dict(
                    kind="production",
                    ok=True,
                    phase="final",
                    status="review",
                    original=body.message,
                    session_id=self.sid,
                    source_turn=turn,
                    basis=ctx.version,
                    selected=[],
                    draft_id=uuid4().hex,
                    summary=[step.label(self.p.config.race) for step in mission.steps],
                    steps=[step.model_dump(exclude_none=True) for step in mission.steps],
                    memory_write=False,
                    can_dispatch=False,
                    remaining_ms=35000,
                )
                self._mission = (ctx, self.clock(), mission, draft)
                return self._decorate(draft)
            data = self.book.preview(self.sid, uuid4().hex, body, async_mode=True)
            return self._decorate(data)

    def poll(self, turn, ticket):
        with self.serial:
            self._same_game()
            return self._decorate(self.book.poll(self.sid, PollInput(turn=turn, ticket=ticket)))

    def discard(self, turn):
        with self.serial:
            self._same_game()
            if turn != self._last_turn:
                raise ContextError("只能撤回当前预览。")
            self._mission = None
            return self.book.discard(self.sid, turn)

    def confirm(self, ref: dict, *, request_id: str, selected=()):
        token = Confirmation.model_validate(ref)
        if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
            raise ContextError("需要唯一的确认请求编号。")
        if tuple(selected) != tuple(token.selected):
            raise ContextError("选区变化，不能沿用原草案。")
        # Same lock order as PreviewBook. No model call, HTTP or disk I/O under the pipeline lock.
        with self.serial, self.book.lock, self.p._mutex:
            self._same_game()
            if token.session_id != self.sid:
                raise ContextError("其他对局的确认无效。")
            if request_id in self._consumed:
                saved, reply = self._consumed[request_id]
                if token != saved:
                    raise ContextError("该编号已确认另一份草案。")
                if reply is None:
                    raise ContextError("已尝试提交，请检查执行回执。")
                return deepcopy(reply)
            self.coordinator.current()
            context = self._context(selected)
            if token.source_turn != self._last_turn or context.revision != self.p.control.revision:
                raise ContextError("请按最新指令和战况重新预览。")
            mission = None
            if self._mission:
                base, start, mission, data = self._mission
                if not base.is_current(context, self.clock() - start):
                    raise ContextError("生产草案已失效。")
            else:
                entry = self.book.latest
                if not entry or not entry.result or entry.held:
                    raise ContextError("还没有完整通过复核的草案。")
                self.book._valid(entry, context)
                base = entry.basis
                data = entry.result
            if not data.get("draft_id") or token.model_dump() != reference(data):
                raise ContextError("草案不匹配或已作废。")
            if not mission:
                changes = translate(data, context.game_time)
            # Consume before effects. Unknown outcomes must be reconciled, never auto-resubmitted.
            self._mission = None
            self.book.latest = None
            self._consumed[request_id] = (token, None)
            if len(self._consumed) > 512:
                self._consumed.popitem(last=False)
            if mission:
                reply = self.coordinator.execute(mission, base, "agent-" + token.draft_id)
            else:
                reply = self.coordinator.commit(changes, token.basis)
            self._consumed[request_id] = (token, deepcopy(reply))
            return reply

    def bind(self, team, refs, *, basis):
        """Trusted roster sync, never model-generated. Binding itself issues no orders."""
        if isinstance(refs, str):
            raise ContextError("请提供明确的人员名单。")
        with self.serial, self.p._mutex:
            return self.coordinator.commit([dict(cmd="bind", team=team, refs=list(refs))], basis)

    def finish_temporary(self, team, ticket, *, basis):
        with self.serial, self.p._mutex:
            return self.coordinator.commit([dict(cmd="finish", team=team, ticket=ticket)], basis)

    def signal(self, plan_id, *, cancel=False):
        with self.serial, self.p._mutex:
            return self.coordinator.signal(plan_id, "cancel_plan" if cancel else "continue_plan")

    def player_attack_signal(self, session_id, goal_id, version, allow, at):
        with self.serial, self.p._mutex:
            self._same_game()
            ok = self.coordinator.current().signal_attack(session_id, goal_id, version, allow, at)
            if ok:
                self.p.control.directives.publish(self.p)
            return ok

    def status(self):
        with self.serial, self.p._mutex:
            s = self.coordinator.current()
            mission = self.p.control.runner.snapshot()
            if mission and self.p.control.runner.plan_id not in self.coordinator.missions:
                mission = None
            return deepcopy(
                dict(
                    session_id=self.sid,
                    goals=s.snapshot(),
                    mission=mission,
                    blocked=list(self.p.directive_permit.events),
                    receipts=list(self.p.control.receipts.events)[-20:],
                )
            )
