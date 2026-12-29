"""Keep clear ownership changes responsive while unrelated earlier requests are still pending."""

import json

from .action_slots import ACTION_SYSTEM
from .action_slots import complete as strict_complete
from .directive_parser import ACTIONS
from .preview_policy import routed
from .task_router import Plan, plan


def current_plan(row: dict) -> Plan:
    result = plan(row)
    if not row.get("previous") or row.get("draft") or row.get("selected") or result.route.reason != "linked_clauses":
        return result
    # If both independent parses agree on a single, explicitly named owner,
    # a clause preserving another team does not require the previous model answer.
    legacy = routed(row)
    if legacy.mode != "direct" or legacy.reason != "ownership":
        return result
    scoped = plan(dict(row, previous=[]))
    if scoped.route.mode == "direct" and scoped.route.reason == "scoped_tasks" and scoped.route.ops == legacy.ops:
        return scoped
    return result


def complete(decision, row, ask):
    """Permit a bare enum only when exactly one verb is missing. Never extract from prose."""

    def request(prompt, system):
        value = ask(prompt, system)
        if (
            system == ACTION_SYSTEM
            and len(decision.holes) == 1
            and isinstance(value, str)
            and len(value.strip()) == 1
            and value.strip() in ACTIONS
        ):
            return json.dumps([value.strip()], ensure_ascii=False)
        return value

    return strict_complete(decision, row, request)
