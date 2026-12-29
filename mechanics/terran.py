"""Terran mechanics implementation (M2).

Every rule the terran path needs is catalog-driven, so the implementation itself lives in
``GenericRaceMechanics``; this class only pins the race.  Terran-specific rules that the
catalog cannot express would be overridden here.
"""

from __future__ import annotations

from .base import GenericRaceMechanics


class TerranMechanics(GenericRaceMechanics):
    """人族机制：规则全部由 catalog 驱动，这里只是钉死种族。"""

    race = "terran"

    def __init__(self) -> None:
        super().__init__("terran")
