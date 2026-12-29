"""Explicitly enabled confirmation of the server's latest reviewed draft.

This private channel accepts no command text, model reply or unit orders from
the browser. The process owning the pipeline rechecks the original basis.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic

from core.directive_coordinator import DirectiveCoordinator, translate
from planning.decision_context import ContextError, DecisionContext
from runtime.permit_view import PermitView


@dataclass(frozen=True)
class ReviewedDraft:
    context: DecisionContext
    created: float
    data: dict


def accept_review(p, packet: dict) -> dict:
    draft = packet.get("draft")
    if not isinstance(draft, ReviewedDraft) or not p.config.directive_confirm or p.config.race != "terran":
        return {"ok": False, "error": "本局未开放任务确认。"}
    with p._mutex:
        try:
            if not p.control.receipts or not p.control.directives or p.port is None:
                raise ContextError("执行回执或本局目标记录不可用。")
            token = draft.context
            if p.control.session_id != token.session:
                raise ContextError("对局已更换。")
            owner = DirectiveCoordinator(p)
            owner.current()
            now = DecisionContext.capture(p.state_provider() or {}, token.selection)
            if not token.is_current(now, monotonic() - draft.created) or now.revision != p.control.revision:
                raise ContextError("任务、选区或战况已变化，请重新预览。")
            data = draft.data
            if (
                data["session_id"] != now.session
                or data["basis"] != now.version
                or tuple(data["selected"]) != token.selection
            ):
                raise ContextError("待确认的草案与本局不匹配。")
            # Derive lifetimes from the actual confirmation frame, never preview time.
            changes = translate(data, now.game_time)
            result = owner.commit(changes, now.version)
            if p.directive_permit is None:
                gate = PermitView(now.session)
                for team, refs in owner.store.bindings.items():
                    gate.bind(team, refs)
                p.directive_permit = gate
            return result
        except ContextError as exc:
            return {"ok": False, "error": str(exc), "orders_submitted": False}
