"""Request models whose fields reach the cockpit DOM (006 P0-5 / P1-5).

instance_id / group_id are chosen by the player (or by the LLM) and are rendered into the
cockpit, so they are whitelisted here as the second line of defence behind the frontend
escaping. Everything else in an assembly patch stays editor-defined: the editor already
answers unknown operations with a readable message, and turning that into a 422 would make
"this is not an assembly edit" less clear, not more safe.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, field_validator

ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _checked_id(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not ID_PATTERN.match(value):
        raise ValueError(f"{field} must match {ID_PATTERN.pattern}")
    return value


class FlowPatchRequest(BaseModel):
    """One assembly edit posted to /api/flow/patch."""

    op: str
    instance_id: str | None = None
    group_id: str | None = None
    strategy_ref: str | None = None
    module_ref: str | None = None
    path: str | None = None
    value: Any = None
    version: int | None = None
    bindings: dict[str, Any] | None = None
    params: dict[str, Any] | None = None
    position: int | None = None
    order: list[str] | None = None
    spec: dict[str, Any] | None = None

    @field_validator("instance_id", "group_id")
    @classmethod
    def _valid_id(cls, value: str | None) -> str | None:
        return _checked_id(value, "instance_id/group_id")

    @field_validator("order")
    @classmethod
    def _valid_order(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        for item in value:
            _checked_id(item, "order id")
        return value


class TacticsApplyRequest(BaseModel):
    """Attach a generated strategy to a group."""

    strategy: dict[str, Any]
    instance_id: str = "custom"
    group_id: str = "main_group"

    @field_validator("instance_id", "group_id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        checked = _checked_id(value, "instance_id/group_id")
        if checked is None:  # defensive: pydantic hands us a str here
            raise ValueError("instance_id/group_id is required")
        return checked
