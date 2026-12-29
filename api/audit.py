"""Production audit ledger for the planning workbench (006: bounded, monotonic ids).

Rollback only ever reaches back through the plan history (capped at 20 entries), so this
ledger needs to outlive a game, not grow forever: without a cap a long cockpit session
leaks memory, and deriving ids from len() would repeat them once the cap trims.
"""

from __future__ import annotations

from typing import Any

LIMIT = 200

audit_log: list[dict[str, Any]] = []
_seq = 0


def next_audit_id() -> str:
    """Monotonic id: the length-derived one would repeat after the cap trims."""
    global _seq
    _seq += 1
    return f"prod-{_seq}"


def record_audit(entry: dict[str, Any]) -> None:
    """Append one entry, keeping the newest LIMIT rows."""
    audit_log.append(entry)
    del audit_log[:-LIMIT]
