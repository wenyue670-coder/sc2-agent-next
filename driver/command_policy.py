"""CommandPolicy: spec-003 V1 action atoms -> SC2 ability mapping (M8).

This table is the single place where action atoms map to burnysc2 ability
names.  It is data, not business logic; driver still owns the actual command
construction.  Follow is software-simulated with MOVE (driver_spike §1.7);
load/unload/use_ability are marked PENDING until M0.5 remaining probes pass.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_POLICY_PATH = Path(__file__).with_name("command_policy.json")


@dataclass(frozen=True, slots=True)
class CommandPolicyEntry:
    action: str
    ability: str
    status: str  # verified | software_sim | pending
    note: str = ""


class CommandPolicy:
    def __init__(self, entries: dict[str, CommandPolicyEntry]):
        self._entries = entries

    @classmethod
    def load(cls, path: Path | None = None) -> CommandPolicy:
        path = path or _POLICY_PATH
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = {
            item["action"]: CommandPolicyEntry(
                action=item["action"],
                ability=item["ability"],
                status=item["status"],
                note=item.get("note", ""),
            )
            for item in data["actions"]
        }
        return cls(entries)

    def get(self, action: str) -> CommandPolicyEntry | None:
        return self._entries.get(action)

    def actions(self) -> tuple[str, ...]:
        return tuple(self._entries.keys())

    def verified_actions(self) -> tuple[str, ...]:
        return tuple(a for a, e in self._entries.items() if e.status == "verified")
