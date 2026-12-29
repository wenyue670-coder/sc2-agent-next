"""T30: cross-module property tests for pool, allocator, macro plan and reload.

Each property uses ``random.Random(seed)`` for a small, finite state sequence; there is no
Hypothesis dependency and no unbounded loop/sleep.  A property passes only when its semantic
assertions hold, and one test proves the pool property goes red when a fixed behaviour is
reverted.
"""

from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from flow.compiler import CompileError
from flow.ir import FlowIR, StepIR
from game import Point2, UnitInstance
from runtime.allocator import AllocationRequest, TaskAllocator, Unit
from runtime.executor import FlowRuntimeExecutor
from runtime.flow_reload import FlowReloader, FlowReloadError
from runtime.group_manager import GroupManager
from runtime.macro import MacroConfig, plan_macro
from runtime.unit_pool import UnitPool
from tests.support.repair_fixtures import CATALOG, building, runtime_signature, state, unit

POOL_REFS = ("u0", "u1", "u2", "u3", "u4")
POOL_GROUPS = ("g0", "g1")
POOL_TYPES = ("terran/marine", "terran/scv")


# ---------------------------------------------------------------------------
# Unit pool: one owner per ref, tracked set equals the current own snapshot
# ---------------------------------------------------------------------------


POOL_ABSENT_FRAMES = 4


def _snapshot(rng: random.Random, frame: int) -> tuple:
    """Finite snapshot sequence: u0 really leaves the snapshot every 4th frame.

    A real death/leaving is "the ref is not in the snapshot at all", not an owner flip, so
    u0 is omitted and its owner is always ours while present.  The other refs keep the seeded
    random type/position/hp/ownership so the existing churn paths stay exercised.
    """
    items = []
    for ref in POOL_REFS:
        if ref == "u0" and frame % POOL_ABSENT_FRAMES == POOL_ABSENT_FRAMES - 1:
            continue
        items.append(
            unit(
                ref,
                rng.choice(POOL_TYPES),
                owner=0 if ref == "u0" else rng.choice((0, 0, 0, 1)),
                x=float(frame * 10 + rng.randint(0, 5)),
                hp=float(rng.randint(1, 45)),
            )
        )
    return tuple(items)


def _assert_pool_invariants(pool: UnitPool, snapshot) -> None:
    own = {item.unit_ref: item for item in snapshot if item.owner == 0}
    buckets = [pool.free, pool.user_leased, *pool.flow_leased.values()]
    tracked: list[str] = []
    for bucket in buckets:
        tracked.extend(bucket.keys())
    assert len(tracked) == len(set(tracked)), f"a ref lives in more than one pool: {tracked}"
    assert set(tracked) == set(own), "tracked set must equal the current own snapshot"
    for bucket in buckets:
        for ref, stored in bucket.items():
            assert stored == own[ref], f"{ref} is stale: {stored!r} != {own[ref]!r}"
            assert stored.owner == 0, f"{ref} is not ours"


def _random_pool_step(rng: random.Random, pool: UnitPool) -> None:
    choice = rng.randrange(6)
    if choice == 0:
        free_refs = list(pool.free)
        if free_refs:
            refs = free_refs[: rng.randint(1, min(2, len(free_refs)))]
            pool.lease(rng.choice(POOL_GROUPS), [pool.free[ref] for ref in refs])
    elif choice == 1:
        group_id = rng.choice(POOL_GROUPS)
        refs = list(pool.flow_leased.get(group_id, {}))
        if refs:
            pool.release(group_id, refs[: rng.randint(1, len(refs))])
    elif choice == 2:
        source, target = rng.sample(POOL_GROUPS, 2)
        refs = list(pool.flow_leased.get(source, {}))
        if refs:
            pool.transfer(source, target, refs[: rng.randint(1, len(refs))])
    elif choice == 3:
        refs = sorted(pool.known_refs())
        if refs:
            pool.user_takeover(rng.choice(refs))
    elif choice == 4:
        refs = list(pool.user_leased)
        if refs:
            pool.return_user_to_free(rng.choice(refs))


def _pool_trace(seed: int, steps: int = 12) -> tuple[list[tuple], dict[str, int]]:
    rng = random.Random(seed)
    pool = UnitPool()
    trace: list[tuple] = []
    previous_own: set[str] = set()
    counts = {"disappeared": 0, "reappeared": 0, "u0_disappeared": 0, "u0_reappeared": 0}
    for frame in range(steps):
        snapshot = _snapshot(rng, frame)
        current_own = {item.unit_ref for item in snapshot if item.owner == 0}
        gone = previous_own - current_own
        back = current_own - previous_own
        counts["disappeared"] += len(gone)
        counts["reappeared"] += len(back)
        counts["u0_disappeared"] += int("u0" in gone)
        counts["u0_reappeared"] += int("u0" in back)
        # Generator input is part of the contract (T03), so hand sync an iterator.
        pool.sync_from_state(iter(snapshot))
        tracked = pool.known_refs()
        assert tracked.isdisjoint(gone), f"gone refs stayed in some pool: {tracked & gone}"
        assert back <= tracked, f"reappeared refs were not re-adopted: {back - tracked}"
        _random_pool_step(rng, pool)
        _assert_pool_invariants(pool, snapshot)
        trace.append(
            (
                tuple(sorted(pool.known_refs())),
                tuple(sorted(pool.free)),
                tuple(sorted(pool.user_leased)),
                tuple((gid, tuple(sorted(group))) for gid, group in sorted(pool.flow_leased.items())),
            )
        )
        previous_own = current_own
    assert counts["disappeared"] > 0, "the sequence never lost a live own ref"
    assert counts["reappeared"] > 0, "the sequence never re-adopted a returning own ref"
    assert counts["u0_disappeared"] > 0 and counts["u0_reappeared"] > 0, "u0 lifecycle did not run"
    return trace, counts


def test_unit_pool_property_holds_for_fixed_seeds() -> None:
    for seed in (1, 7, 19):
        first, first_counts = _pool_trace(seed)
        second, second_counts = _pool_trace(seed)
        assert first == second, "the same seed must replay the same pool states"
        assert first_counts == second_counts


def test_pool_sequence_contains_real_death_and_reappearance() -> None:
    _trace, counts = _pool_trace(3)
    assert counts["u0_disappeared"] >= 2, "u0 must really leave the snapshot at least twice"
    assert counts["u0_reappeared"] >= 2, "u0 must return at least twice"
    assert counts["disappeared"] >= counts["u0_disappeared"]
    assert counts["reappeared"] >= counts["u0_reappeared"]


def test_unit_pool_property_catches_a_reverted_snapshot_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    # Positive control first: the production implementation passes this seed.
    _pool_trace(3)
    original_sync = UnitPool.sync_from_state

    def stale_values_sync(self: UnitPool, state_units) -> None:
        # Isolated reversion of the snapshot-refresh part of T03 only: pool membership and
        # cleanup still come from the production sync; only surviving refs get their old
        # (stale) values back.  This must go red for the freshness assertion, not for the
        # tracked-set assertion.
        previous: dict[str, UnitInstance] = {}
        for bucket in (self.free, self.user_leased, *self.flow_leased.values()):
            previous.update(bucket)
        original_sync(self, state_units)  # one pass; the input iterator is never reused
        for bucket in (self.free, self.user_leased, *self.flow_leased.values()):
            for ref in list(bucket):
                if ref in previous:
                    bucket[ref] = previous[ref]

    with monkeypatch.context() as context:
        context.setattr(UnitPool, "sync_from_state", stale_values_sync)
        with pytest.raises(AssertionError, match="stale"):
            _pool_trace(3)
    _pool_trace(3)  # restored implementation passes the same seed again


# ---------------------------------------------------------------------------
# Allocator: outputs come from candidates, globally unique, total <= candidates
# ---------------------------------------------------------------------------


def _allocator_case(rng: random.Random) -> tuple[list[Unit], list[AllocationRequest]]:
    candidates = [
        Unit(
            f"c{index}",
            rng.choice(("terran/marine", "terran/medivac")),
            Point2(float(rng.randint(0, 4)), float(rng.randint(0, 4))),
        )
        for index in range(rng.randint(0, 6))
    ]
    requests: list[AllocationRequest] = []
    for index in range(rng.randint(1, 4)):
        selected_types = rng.sample(("terran/marine", "terran/medivac"), rng.randint(1, 2))
        composition: dict[str, dict[str, int | None]] = {}
        for type_ref in selected_types:
            target = rng.randint(0, 3)
            composition[type_ref] = {"min": rng.randint(0, 2), "target": target, "max": rng.randint(target, 3)}
        filters = {"type_in": [rng.choice(("terran/marine", "terran/medivac"))]} if rng.random() < 0.3 else {}
        requests.append(
            AllocationRequest(
                request_id=f"r{index}",
                group_id=f"g{index}",
                composition=composition,
                anchor=Point2(float(rng.randint(0, 5)), float(rng.randint(0, 5))),
                filters=filters,
                priority=rng.choice(("strategy", "tactical", "user")),
                pool_key=rng.choice(("p0", "p1")),
                share=rng.choice((None, 30, 60, 100)),
                seq=index,
            )
        )
    return candidates, requests


def _assert_allocator_invariants(
    candidates: list[Unit],
    requests: list[AllocationRequest],
    result,
) -> None:
    candidate_types = {item.id: item.type_ref for item in candidates}
    assigned = [uid for group_ids in result.assignments.values() for uid in group_ids]
    assert len(assigned) == len(set(assigned)), "a candidate ref was assigned more than once"
    assert set(assigned) <= set(candidate_types), "allocation invented refs outside the candidates"
    assert len(assigned) <= len(candidates), "allocated more units than the candidates offer"
    by_group = {request.group_id: request for request in requests}
    for group_id, unit_ids in result.assignments.items():
        request = by_group[group_id]
        for uid in unit_ids:
            type_ref = candidate_types[uid]
            assert type_ref in request.composition, f"{group_id} received {type_ref} outside its composition"
            type_in = (request.filters or {}).get("type_in")
            if type_in:
                assert type_ref in type_in, f"{group_id} received a filtered-out type {type_ref}"


def test_allocator_property_holds_and_is_deterministic() -> None:
    for seed in (2, 11, 23):
        rng = random.Random(seed)
        candidates, requests = _allocator_case(rng)
        result = TaskAllocator().allocate(candidates, requests)
        _assert_allocator_invariants(candidates, requests, result)
        again = TaskAllocator().allocate(candidates, requests)
        assert again.assignments == result.assignments, "same input must produce the same allocation"


# ---------------------------------------------------------------------------
# Macro plan: accepted batch stays inside resources/supply and uses refs once
# ---------------------------------------------------------------------------


MACRO_BUILDINGS = {
    "terran": ("terran/command_center", "terran/barracks", "terran/supply_depot"),
    "protoss": ("protoss/nexus", "protoss/gateway", "protoss/pylon"),
    "zerg": ("zerg/hatchery", "zerg/spawning_pool", "zerg/extractor"),
}
MACRO_WORKERS = {"terran": "terran/scv", "protoss": "protoss/probe", "zerg": "zerg/drone"}


def _macro_case(rng: random.Random) -> tuple:
    race = rng.choice(("terran", "protoss", "zerg"))
    chosen = rng.sample(MACRO_BUILDINGS[race], rng.randint(0, 3))
    buildings = [
        building(f"b{index}", type_ref, progress=rng.choice((1.0, None, 0.4))) for index, type_ref in enumerate(chosen)
    ]
    units = [unit(f"w{index}", MACRO_WORKERS[race], x=float(index)) for index in range(rng.randint(0, 3))]
    cap = rng.randint(0, 30)
    game_state = state(
        race=race,
        minerals=rng.randint(0, 700),
        gas=rng.randint(0, 300),
        used=rng.randint(0, cap),
        cap=cap,
        units=units,
        buildings=buildings,
    )
    config = MacroConfig(
        race=race,
        worker_target=rng.randint(0, 20),
        army_target=rng.randint(0, 8),
        supply_buffer=rng.randint(0, 3),
        production_building_target=rng.randint(0, 2),
        min_workers_for_production=rng.randint(0, 12),
        expansion_target=rng.randint(1, 2),
        expansion_min_workers=rng.randint(0, 25),
    )
    return game_state, config


def _intent_key(intent) -> tuple:
    return (
        intent.kind,
        intent.type_ref,
        repr(intent.target),
        tuple(intent.unit_refs),
        tuple(sorted((str(key), repr(value)) for key, value in (intent.params or {}).items())),
    )


def _assert_macro_invariants(game_state, config) -> list:
    first = plan_macro(game_state, CATALOG, config)
    second = plan_macro(game_state, CATALOG, config)
    assert [_intent_key(intent) for intent in first] == [_intent_key(intent) for intent in second]

    player = game_state.players[0]
    minerals = 0
    gas = 0
    supply = 0
    refs: list[str] = []
    for intent in first:
        assert intent.unit_refs, f"{intent.kind} intent has no execution ref"
        refs.extend(intent.unit_refs)
        if intent.type_ref is None:
            continue
        entry = CATALOG.resolve(intent.type_ref)
        minerals += int(entry.costs.get("minerals", 0))
        gas += int(entry.costs.get("vespene", 0))
        if intent.kind == "train":
            supply += int(entry.supply_cost or 0)
    assert len(refs) == len(set(refs)), "one execution ref was used by more than one intent"
    assert minerals <= player.minerals, f"batch spent {minerals} minerals of {player.minerals}"
    assert gas <= player.vespene, f"batch spent {gas} gas of {player.vespene}"
    assert supply <= max(0, player.supply_cap - player.supply_used), "batch exceeded free supply"
    return first


def test_macro_plan_property_holds_for_fixed_seeds() -> None:
    total_intents = 0
    for seed in (5, 13, 29):
        rng = random.Random(seed)
        for _ in range(3):
            game_state, config = _macro_case(rng)
            total_intents += len(_assert_macro_invariants(game_state, config))
    assert total_intents > 0, "the generated scenarios must actually exercise accepted intents"


def _terran_anchor_state(minerals: int, gas: int):
    return state(
        minerals=minerals,
        gas=gas,
        used=10,
        cap=50,
        units=[unit("w0", "terran/scv"), unit("w1", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("bar", "terran/barracks"),
            building("dep", "terran/supply_depot"),
        ],
    )


def _terran_anchor_config() -> MacroConfig:
    return MacroConfig(
        race="terran",
        worker_target=8,
        army_target=4,
        production_building_target=1,
        expansion_target=1,
        min_workers_for_production=0,
        gas_miners=0,
    )


def _build(intents, type_ref: str) -> bool:
    return any(intent.kind == "build" and intent.type_ref == type_ref for intent in intents)


def _train(intents, type_ref: str) -> bool:
    return any(intent.kind == "train" and intent.type_ref == type_ref for intent in intents)


def _accepted_gas_costs(intents) -> int:
    total = 0
    for intent in intents:
        if intent.type_ref is None:
            continue
        total += int(CATALOG.resolve(intent.type_ref).costs.get("vespene", 0))
    return total


def test_macro_batches_cover_multi_action_gas_and_budget_boundaries() -> None:
    # Reviewer-verified deterministic family: the same batch property runs on all anchors.
    anchor_results = {}
    for minerals, gas in ((300, 100), (249, 100), (300, 99)):
        planned = _assert_macro_invariants(_terran_anchor_state(minerals, gas), _terran_anchor_config())
        anchor_results[(minerals, gas)] = planned
        spent_gas = _accepted_gas_costs(planned)
        assert spent_gas <= gas

    rich = anchor_results[(300, 100)]
    assert _build(rich, "terran/factory")
    assert _train(rich, "terran/scv") and _train(rich, "terran/marine")
    assert len(rich) >= 3, "the rich anchor must exercise a multi-action batch"

    mineral_limited = anchor_results[(249, 100)]
    assert _build(mineral_limited, "terran/factory")
    assert _train(mineral_limited, "terran/scv")
    assert not _train(mineral_limited, "terran/marine"), "249 minerals must not accept the full 250-mineral batch"
    assert len(mineral_limited) == 2

    gas_limited = anchor_results[(300, 99)]
    assert not _build(gas_limited, "terran/factory"), "99 gas must reject the 100-gas factory"
    assert _train(gas_limited, "terran/scv") and _train(gas_limited, "terran/marine")

    # Small fixed-seed exploration near the same boundaries, through the same batch property.
    max_batch_length = max(len(planned) for planned in anchor_results.values())
    gas_positive_batches = sum(1 for planned in anchor_results.values() if _accepted_gas_costs(planned) > 0)
    factory_accepted = sum(1 for planned in anchor_results.values() if _build(planned, "terran/factory"))
    factory_rejected = len(anchor_results) - factory_accepted
    for seed in (31, 32):
        rng = random.Random(seed)
        for _ in range(3):
            minerals = rng.choice((298, 299, 300, 301, 302))
            gas = rng.choice((99, 100, 101))
            planned = _assert_macro_invariants(_terran_anchor_state(minerals, gas), _terran_anchor_config())
            max_batch_length = max(max_batch_length, len(planned))
            gas_positive_batches += int(_accepted_gas_costs(planned) > 0)
            has_factory = _build(planned, "terran/factory")
            factory_accepted += int(has_factory)
            factory_rejected += int(not has_factory)

    assert max_batch_length >= 2, "some accepted batch must contain more than one action"
    assert gas_positive_batches > 0, "some accepted action must actually cost vespene"
    assert factory_accepted > 0 and factory_rejected > 0, "both sides of the 100-gas boundary must be exercised"


# ---------------------------------------------------------------------------
# Reload: every enumerated failure point leaves pools/groups/strategies equal
# ---------------------------------------------------------------------------


def _reload_runtime(seed: int):
    rng = random.Random(seed)
    pool = UnitPool()
    pool.sync_from_state([unit(f"u{index}", "terran/scv") for index in range(rng.randint(1, 3))])
    groups = GroupManager(pool)
    groups.create_group("busy", {}, [])
    executor = FlowRuntimeExecutor(groups)
    ir = FlowIR(
        initial_step="s",
        steps=[StepIR("s", {}, [])],
        group_slots=[{"name": "main", "bound_group_id": "busy"}],
    )
    executor.attach("old", ir, ["busy"])

    def ensure(group_id: str) -> None:
        if group_id not in groups.groups:
            groups.create_group_from_pool(group_id, {"terran/scv": {"min": 1, "target": 1, "max": 1}})

    return pool, groups, executor, ensure


def _assembly(bindings: dict[str, str], instance_id: str = "new") -> SimpleNamespace:
    return SimpleNamespace(strategy_instances=[SimpleNamespace(instance_id=instance_id, bindings=bindings)])


def _outer_tables(groups: GroupManager, executor: FlowRuntimeExecutor) -> tuple:
    pool = groups.pool
    return (groups.groups, executor.strategies, pool.free, pool.user_leased, pool.flow_leased)


def _assert_unchanged(groups: GroupManager, executor: FlowRuntimeExecutor, before, outer) -> None:
    assert runtime_signature(groups, executor) == before
    current = _outer_tables(groups, executor)
    assert all(left is right for left, right in zip(outer, current, strict=True))


RELOAD_INJECTIONS = ("compile", "ensure", "preflight", "attach", "reload")


def _reload_failure(monkeypatch: pytest.MonkeyPatch, kind: str, seed: int = 7):
    pool, groups, executor, ensure = _reload_runtime(seed)
    before = runtime_signature(groups, executor)
    outer = _outer_tables(groups, executor)
    assembly = _assembly({"main": "new_group"})
    loader_kwargs = dict(groups=groups, executor=executor, ensure_group=ensure)
    raised: type[Exception] = FlowReloadError

    def compile_side_effect(_assembly):
        groups.create_group("compile_side_effect", {}, [])
        executor.strategies.clear()
        raise CompileError(["compile failed"])

    if kind == "compile":
        loader = FlowReloader(compile_assembly=compile_side_effect, **loader_kwargs)
        raised = CompileError
    elif kind == "ensure":

        def ensure_then_fail(group_id: str) -> None:
            ensure(group_id)
            if group_id == "second":
                raise RuntimeError("ensure failed")

        assembly = _assembly({"main": "first", "extra": "second"})
        loader = FlowReloader(
            compile_assembly=lambda _a: [FlowIR()],
            ensure_group=ensure_then_fail,
            groups=groups,
            executor=executor,
        )
        raised = RuntimeError
    elif kind == "preflight":
        # The group is created inside the transaction and released before preflight checks
        # it; the pre-call snapshot must be what the rollback restores.
        def ensure_released(group_id: str) -> None:
            ensure(group_id)
            groups.release(group_id)

        assembly = _assembly({"main": "released_group"})
        loader = FlowReloader(
            compile_assembly=lambda _a: [FlowIR()],
            ensure_group=ensure_released,
            groups=groups,
            executor=executor,
        )
    elif kind == "attach":
        original_attach = executor.attach

        def attach_then_fail(*args, **kwargs):
            original_attach(*args, **kwargs)
            raise RuntimeError("injected after mutation")

        monkeypatch.setattr(executor, "attach", attach_then_fail)
        loader = FlowReloader(compile_assembly=lambda _a: [FlowIR()], **loader_kwargs)
        raised = FlowReloadError
    else:
        original_reload = executor.reload_strategy

        def reload_then_fail(*args, **kwargs):
            original_reload(*args, **kwargs)
            raise RuntimeError("injected after mutation")

        monkeypatch.setattr(executor, "reload_strategy", reload_then_fail)
        assembly = _assembly({"main": "busy"}, instance_id="old")
        loader = FlowReloader(compile_assembly=lambda _a: [FlowIR()], **loader_kwargs)
        raised = FlowReloadError

    with pytest.raises(raised):
        loader.reload(assembly)
    _assert_unchanged(groups, executor, before, outer)
    assert pool is groups.pool


@pytest.mark.parametrize("kind", RELOAD_INJECTIONS)
def test_reload_failure_point_restores_all_tables(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    _reload_failure(monkeypatch, kind)


def test_reload_failure_points_restore_every_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    signatures = {}
    for seed in (3, 17):
        _pool, groups, executor, _ensure = _reload_runtime(seed)
        signatures[seed] = runtime_signature(groups, executor)
        for kind in RELOAD_INJECTIONS:
            with monkeypatch.context() as context:
                _reload_failure(context, kind, seed=seed)
    assert len(signatures) == 2
    assert signatures[3] != signatures[17], "seed variation must produce at least two distinct initial runtimes"
