"""Direct player orders lease selected units until the existing idle-return rule."""

from core.execution_receipts import observe
from core.service_context import CommandContext
from game.events import Intent


def submit_user_order(p: CommandContext, intent: Intent, *, protect: bool = True) -> None:
    assert p.port is not None
    if protect and p.pool is not None and p.groups is not None and p._last_enriched is not None:
        now = p._last_enriched.game_time
        for ref in intent.unit_refs:
            for group_id, group in p.groups.groups.items():
                if ref in group.leased_units:
                    if group.status in {"active", "paused"}:
                        p._takeover.note(ref, group_id, now)
                    else:
                        p._takeover.forget(ref)
                        p._takeover.note_free(ref, now)
                    p.groups.user_takeover(group_id, ref)
                    break
            else:
                if ref in p.pool.free:
                    p.pool.user_takeover(ref)
                    p._takeover.note_free(ref, now)
    p.takeover_detector.register_intent(intent, catalog=p.catalog)
    p.port.submit_intents([intent])
    observe(p, "submitted", "player", [intent])
    observer = getattr(getattr(p, "control", None), "directives", None)
    if observer is not None:
        observer.publish(p)
    if p.on_intents_submitted is not None:
        p.on_intents_submitted([intent])
