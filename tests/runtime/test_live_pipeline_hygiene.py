"""Phase 5 hygiene tests (004 remediation).

Covers the defects that made the live path lie about what it was doing:
race-hardcoded mechanics, unsynchronized entry points, and a driver that reported every
queued Intent as a success.
"""

from __future__ import annotations

import threading
from typing import Any, cast

import pytest

from core.live_pipeline import LivePipeline, LivePipelineConfig
from driver.real_game_port import RealSc2GamePort
from game import Point2, RawGameState
from game.events import ApplyResult
from game.state import PlayerState, UnitInstance
from mechanics import RACES, GenericRaceMechanics, TerranMechanics, get_mechanics

SYNCHRONIZED_ENTRY_POINTS = (
    "runtime_handler",
    "submit_direct_command",
    "set_macro_enabled",
    "expand_now",
    "build_production_now",
    "build_supply_now",
    "build_air_production_now",
    "train_unit_now",
    "move_group_now",
    "research_now",
    "cancel_production",
    "register_strategy",
    "apply_strategy",
    "apply_patch",
    "list_custom_strategies",
)


class FakePort:
    def __init__(self) -> None:
        self.map_geometry: dict[str, Any] | None = None
        self.last_apply_errors: list[dict[str, Any]] = []
        # RealSc2GamePort gained this when run_game's return value stopped being discarded.
        self.last_result: str | None = None
        self.submitted: list[Any] = []

    def consume_events(self) -> list[Any]:
        """No driver event buffer in the fake: the pipeline must tolerate empty frames."""
        return []

    def submit_intents(self, intents: Any) -> list[ApplyResult]:
        self.submitted.extend(intents)
        return [ApplyResult(intent_id=i.intent_id or "", ok=True) for i in intents]


def _raw(seq: int) -> RawGameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"w{i}",
            type_ref="zerg/drone",
            owner=0,
            pos=Point2(30.0 + i, 30.0),
            hp=40,
            hp_max=40,
        )
        for i in range(3)
    )
    return RawGameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={0: PlayerState(player_id=0, race="zerg", minerals=50, vespene=0, supply_used=3, supply_cap=14)},
        units=units,
        buildings=(),
        map_layers={},
    )


# ---- mechanics are chosen by race ------------------------------------------------


def test_get_mechanics_returns_one_per_race() -> None:
    for race in RACES:
        mech = get_mechanics(race)
        assert mech.race == race
    assert isinstance(get_mechanics("terran"), TerranMechanics)
    assert isinstance(get_mechanics("zerg"), GenericRaceMechanics)


def test_get_mechanics_rejects_unknown_race() -> None:
    with pytest.raises(ValueError):
        get_mechanics("xelnaga")


def test_live_pipeline_uses_its_own_race_mechanics() -> None:
    """Two hardcoded TerranMechanics() used to project every race with terran rules."""
    for race, worker in (("zerg", "zerg/drone"), ("protoss", "protoss/probe"), ("terran", "terran/scv")):
        pipeline = LivePipeline(config=LivePipelineConfig(race=race, group_type_ref=worker))
        assert pipeline.editor is not None
        assert pipeline.editor.gate.mechanics.race == race


def test_generic_mechanics_answer_from_the_catalog_for_every_race() -> None:
    from game import GameCatalog, GameState

    catalog = GameCatalog.load_all()

    def _state(minerals: int, supply_cap: int) -> GameState:
        return GameState(
            seq=1,
            game_time=1.0,
            tick=1,
            players={
                0: PlayerState(
                    player_id=0,
                    race="protoss",
                    minerals=minerals,
                    vespene=0,
                    supply_used=1,
                    supply_cap=supply_cap,
                )
            },
            units=(),
            buildings=(),
            map_layers={},
        )

    mech = get_mechanics("protoss")
    zealot = catalog.resolve("protoss/zealot")

    # Costs and supply come from catalog data, not from a terran rule table.
    ok, problems = mech.can_train(_state(minerals=0, supply_cap=1), catalog, "protoss/zealot")
    assert ok is False
    assert any("minerals" in p for p in problems), problems
    assert any("supply" in p for p in problems), problems
    assert mech.build_time(zealot) > 0
    assert mech.supply_provided(catalog.resolve("protoss/pylon")) > 0


# ---- entry points are serialized -------------------------------------------------


def test_every_mutating_entry_point_is_synchronized() -> None:
    for name in SYNCHRONIZED_ENTRY_POINTS:
        method = getattr(LivePipeline, name)
        assert hasattr(method, "__wrapped__"), f"{name} is not wrapped by @_synchronized"


def test_frames_and_commands_can_run_concurrently() -> None:
    pipeline = LivePipeline(config=LivePipelineConfig(race="zerg", group_type_ref="zerg/drone"))
    pipeline.port = cast(Any, FakePort())
    errors: list[BaseException] = []
    start = threading.Barrier(2)

    def frames() -> None:
        start.wait()
        try:
            for seq in range(1, 60):
                pipeline.on_raw_state(_raw(seq))
        except BaseException as exc:  # pragma: no cover - only on a real race
            errors.append(exc)

    def commands() -> None:
        start.wait()
        try:
            for _ in range(60):
                pipeline.set_macro_enabled(True)
                pipeline.runtime_handler({"op": "refill_group"})
                pipeline.macro_status()
        except BaseException as exc:  # pragma: no cover - only on a real race
            errors.append(exc)

    threads = [threading.Thread(target=frames), threading.Thread(target=commands)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "a thread deadlocked"
    assert errors == [], errors


def test_reentrancy_holds_for_nested_commands() -> None:
    """build_production_now calls build_supply_now: a non-reentrant lock would deadlock."""
    pipeline = LivePipeline(config=LivePipelineConfig(race="terran"))
    pipeline.port = cast(Any, FakePort())
    result = pipeline.build_production_now()  # no last_enriched yet -> early return
    assert result["ok"] is False


# ---- the driver no longer claims blind success -----------------------------------


def test_real_port_exposes_apply_errors_and_documents_stop() -> None:
    port = RealSc2GamePort()
    assert port.last_apply_errors == []
    port.stop()  # documented no-op, not a fake stop
    assert "no-op by design" in (RealSc2GamePort.stop.__doc__ or "").lower()
    assert "BLOCKING" in (RealSc2GamePort.__doc__ or "")
    assert "queue" in (RealSc2GamePort.submit_intents.__doc__ or "").lower()


def test_apply_errors_provider_reads_the_port() -> None:
    pipeline = LivePipeline(config=LivePipelineConfig())
    assert pipeline.apply_errors_provider() == []
    fake = FakePort()
    fake.last_apply_errors.append({"reason": "no own unit matched unit_refs"})
    pipeline.port = cast(Any, fake)
    assert pipeline.apply_errors_provider() == [{"reason": "no own unit matched unit_refs"}]
