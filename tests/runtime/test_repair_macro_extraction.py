"""T16: pure relocation of macro candidate generation must not change the plan.

The digest below was computed from ``plan_macro`` BEFORE the extraction (saved under
``artifacts/repair-t16/before.json``), covering the real terran snapshot frames plus one
rich synthetic state per race.  It pins kind/type_ref/unit_refs/target/params/reason and
the list order, so a behaviour change during the relocation cannot pass silently.
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

import runtime.macro as macro
from game import BuildingInstance, GameState, GridPos, Placement, PlayerState, Point2, UnitInstance
from game.catalog import GameCatalog
from runtime.macro import MacroConfig, plan_macro, propose_macro
from tests.support.snapshots import real_frames

ROOT = Path(__file__).resolve().parents[2]
CATALOG = GameCatalog.load_all()
BASELINE_SHA256 = "9ba28be2d35ef7a2fb302a1188ca687d8680cef456aba4a2f05a067e3cb377ac"


def _unit(ref: str, type_ref: str, *, owner: int = 0, mining: bool = True, x: float = 0.0, y: float = 0.0):
    orders = ({"ability": "HARVEST_GATHER", "target": "m1"},) if mining else ()
    return UnitInstance(
        unit_ref=ref,
        type_ref=type_ref,
        owner=owner,
        pos=Point2(x, y),
        hp=45.0,
        hp_max=45.0,
        orders=orders,
    )


def _building(ref: str, type_ref: str, *, x: int = 0, y: int = 0, size: int = 5):
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(x, y), size),
        hp=1000.0,
        hp_max=1000.0,
        progress=1.0,
    )


def _state(units, buildings, *, minerals=1000, vespene=1000, used=10, cap=20, race="terran", game_time=600.0):
    return GameState(
        seq=1,
        game_time=game_time,
        tick=1,
        players={
            0: PlayerState(
                player_id=0,
                race=race,
                minerals=minerals,
                vespene=vespene,
                supply_used=used,
                supply_cap=cap,
            )
        },
        units=tuple(units),
        buildings=tuple(buildings),
        map_layers={},
    )


def _serialize(intents):
    out = []
    for intent in intents:
        target = intent.target
        if hasattr(target, "x") and hasattr(target, "y"):
            target = {"x": target.x, "y": target.y}
        out.append(
            {
                "kind": intent.kind,
                "type_ref": intent.type_ref,
                "unit_refs": list(intent.unit_refs),
                "target": target,
                "params": dict(intent.params),
                "reason": intent.reason,
            }
        )
    return out


def _scenarios(planner) -> dict[str, object]:
    result: dict[str, object] = {}
    config = MacroConfig(race="terran", worker_target=20, army_target=8)
    frames = real_frames("terran")
    assert frames, "the committed real terran snapshot fixture is missing"
    result["real_terran_frames"] = [
        {"game_time": frame.game_time, "intents": _serialize(planner(frame, CATALOG, config))} for frame in frames
    ]

    terran = _state(
        [_unit(f"w{i}", "terran/scv") for i in range(12)]
        + [_unit("g0", "neutral/vespene_geyser", owner=-1, mining=False)],
        [_building("cc", "terran/command_center"), _building("bar", "terran/barracks", x=20, y=0, size=3)],
        minerals=1750,
        vespene=2000,
        used=13,
        cap=13,
    )
    result["synthetic_terran"] = _serialize(
        planner(terran, CATALOG, MacroConfig(race="terran", worker_target=12, army_target=0))
    )

    protoss = _state(
        [_unit(f"p{i}", "protoss/probe") for i in range(14)]
        + [_unit("g0", "neutral/vespene_geyser", owner=-1, mining=False)],
        [_building("nex", "protoss/nexus"), _building("gw", "protoss/gateway", x=20, y=0, size=3)],
        minerals=800,
        vespene=2000,
        used=15,
        cap=15,
        race="protoss",
    )
    result["synthetic_protoss"] = _serialize(
        planner(protoss, CATALOG, MacroConfig(race="protoss", worker_target=20, army_target=8))
    )

    zerg = _state(
        [_unit(f"d{i}", "zerg/drone") for i in range(14)]
        + [_unit("g0", "neutral/vespene_geyser", owner=-1, mining=False)],
        [
            _building("hatch", "zerg/hatchery"),
            _building("pool", "zerg/spawning_pool", x=20, y=0, size=3),
        ],
        minerals=800,
        vespene=2000,
        used=15,
        cap=15,
        race="zerg",
    )
    result["synthetic_zerg"] = _serialize(
        planner(zerg, CATALOG, MacroConfig(race="zerg", worker_target=20, army_target=8))
    )
    return result


def _digest(payload: dict[str, object]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def test_candidate_semantics_stay_frozen_by_the_pre_relocation_digest():
    # T19 changed plan_macro's responsibility (auto batch), so the frozen digest now pins
    # propose_macro - the candidate semantics it was always meant to protect - not the new
    # budgeted auto plan.  The constant is not recomputed for the new auto results.
    payload = _scenarios(propose_macro)
    assert _digest(payload) == BASELINE_SHA256
    # The synthetic states exercise gas/build/train/research/morph/supply branches; a
    # silently shortened candidate view must fail even if the digest constant were edited.
    assert payload["synthetic_terran"]
    assert payload["synthetic_protoss"]
    assert payload["synthetic_zerg"]
    real_terran_frames = payload["real_terran_frames"]
    assert isinstance(real_terran_frames, list)
    assert any(frame["intents"] for frame in real_terran_frames)


def test_auto_plan_is_budgeted_supply_first_and_derived_from_candidates():
    gs = _state(
        [_unit("w0", "terran/scv")],
        [_building("cc", "terran/command_center"), _building("bar", "terran/barracks", x=20, y=0, size=3)],
        minerals=200,
        vespene=1000,
        used=14,
        cap=14,
    )
    config = MacroConfig(race="terran", worker_target=16, army_target=8)
    candidates = propose_macro(gs, CATALOG, config)
    planned = plan_macro(gs, CATALOG, config)

    assert planned, "a supply-tight, funded frame must still yield a recovery order"
    # The auto batch is a subset of the supply-first ordered candidates; compare the frozen
    # serialized fields rather than object identity across separate planner calls.
    types = macro._race_types("terran")
    supply_types = {
        value for value in (types["supply_build_type"], types["supply_train_type"]) if isinstance(value, str)
    }
    ordered_candidates = [candidate for candidate in candidates if candidate.type_ref in supply_types]
    ordered_candidates += [candidate for candidate in candidates if candidate.type_ref not in supply_types]
    ordered_keys = [json.dumps(_serialize([candidate])[0], sort_keys=True) for candidate in ordered_candidates]
    planned_keys = [json.dumps(_serialize([intent])[0], sort_keys=True) for intent in planned]
    positions = [ordered_keys.index(key) for key in planned_keys]
    assert positions == sorted(positions)
    assert len(set(positions)) == len(positions)
    # 0 free supply is tight: the race's supply provider candidate must be ordered first.
    assert planned[0].kind == "build" and planned[0].type_ref == "terran/supply_depot"
    # Batch budget: accepted total stays inside the observed balance.
    spent_minerals = sum(int(CATALOG.resolve(str(i.type_ref)).costs["minerals"]) for i in planned if i.type_ref)
    spent_vespene = sum(int(CATALOG.resolve(str(i.type_ref)).costs["vespene"]) for i in planned if i.type_ref)
    assert spent_minerals <= 200
    assert spent_vespene <= 1000
    # Mutex + parallelism: one action per execution ref, but different producers may both act.
    refs = [ref for intent in planned for ref in intent.unit_refs]
    assert len(refs) == len(set(refs))
    assert len(planned) >= 2
    # The unaffordable factory candidate was rejected, not silently kept.
    assert not any(intent.type_ref == "terran/factory" for intent in planned)


def test_auto_plan_does_not_train_and_research_from_the_same_barracks():
    gs = _state(
        [_unit("w0", "terran/scv")],
        [_building("cc", "terran/command_center"), _building("bar", "terran/barracks", x=20, y=0, size=3)],
        minerals=1000,
        vespene=1000,
        used=5,
        cap=20,
    )
    config = MacroConfig(race="terran", worker_target=16, army_target=8)
    planned = plan_macro(gs, CATALOG, config)
    barracks_actions = [intent for intent in planned if intent.unit_refs == ("bar",)]
    assert len(barracks_actions) == 1, [(intent.kind, intent.type_ref) for intent in barracks_actions]


def test_race_types_monkeypatch_seam_still_steers_candidate_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    types = macro._race_types("terran")
    types["research_upgrades"] = ["terran/banshee_cloak", "terran/stimpack"]
    calls: list[str] = []

    def patched(race: str) -> dict[str, object]:
        calls.append(race)
        return types

    monkeypatch.setattr(macro, "_race_types", patched)
    state = _state(
        [_unit("w1", "terran/scv")],
        [_building("bar", "terran/barracks", x=0, y=0, size=3)],
        minerals=2000,
        vespene=2000,
        used=1,
        cap=20,
    )
    config = MacroConfig(enabled=True, race="terran", worker_target=0, army_target=0)
    researched = [intent.type_ref for intent in propose_macro(state, CATALOG, config) if intent.kind == "research"]
    assert researched == ["terran/stimpack"], "the monkeypatched type table must be used per call"
    assert calls == ["terran"]


def _imports_macro(target: ast.AST) -> bool:
    if isinstance(target, ast.ImportFrom) and target.level == 1 and target.module == "macro":
        return True
    if isinstance(target, ast.ImportFrom) and target.module == "runtime.macro":
        return True
    if isinstance(target, ast.Import):
        return any(alias.name in {"runtime.macro", "macro"} for alias in target.names)
    return False


def test_candidates_module_imports_macro_only_under_type_checking() -> None:
    """No runtime cycle: macro must only be imported for type annotations."""
    path = ROOT / "runtime" / "macro_candidates.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[ast.AST, bool]] = []

    def collect(node: ast.AST, guarded: bool) -> None:
        if isinstance(node, ast.If):
            test = node.test
            is_guard = (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
                isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
            )
            for child in node.body:
                collect(child, guarded or is_guard)
            for child in node.orelse:
                collect(child, guarded)
            return
        if _imports_macro(node):
            found.append((node, guarded))
        for child_node in ast.iter_child_nodes(node):
            collect(child_node, guarded)

    collect(tree, False)
    assert found, "expected the TYPE_CHECKING import of MacroConfig"
    assert all(guarded for _node, guarded in found), "runtime.macro import must stay under TYPE_CHECKING"
