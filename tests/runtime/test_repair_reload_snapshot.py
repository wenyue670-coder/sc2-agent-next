"""T13: reload snapshot copies only mutable runtime tables and restores in place."""

from __future__ import annotations

from collections.abc import Callable

from flow.ir import FlowIR, StepIR
from game import Point2, UnitInstance
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.reload_snapshot import ReloadSnapshot
from runtime.unit_pool import UnitPool
from tests.support.repair_fixtures import runtime_signature


def _unit(ref: str, *, production: dict | None = None) -> UnitInstance:
    return UnitInstance(
        unit_ref=ref,
        type_ref="terran/marine",
        owner=0,
        pos=Point2(0.0, 0.0),
        hp=45.0,
        hp_max=45.0,
        production=production or {},
    )


def _runtime() -> tuple[GroupManager, FlowRuntimeExecutor]:
    pool = UnitPool()
    # u1 carries a MappingProxyType production map: a naive deepcopy of the whole pool would
    # raise "cannot pickle 'mappingproxy' object".
    pool.sync_from_state([_unit("u1", production={"queue": ("terran/marine",)}), _unit("u2"), _unit("u3")])
    groups = GroupManager(pool)
    groups.create_group("busy", {}, [pool.free["u2"]])
    pool.user_takeover("u3")
    executor = FlowRuntimeExecutor(groups)
    ir = FlowIR(
        initial_step="s",
        steps=[StepIR("s", {}, [])],
        group_slots=[{"name": "main", "bound_group_id": "busy"}],
    )
    executor.attach("old", ir, ["busy"])
    return groups, executor


def test_snapshot_handles_mappingproxy_and_restores_the_five_tables():
    groups, executor = _runtime()
    before = runtime_signature(groups, executor)
    snapshot = ReloadSnapshot.capture(groups, executor)

    # Live mutation after the snapshot: release a group, create one, edit a strategy record
    # and touch all three ownership maps.
    groups.release("busy")
    groups.create_group("extra", {}, [])
    executor.strategies["old"].variables["edited"] = 1
    executor.strategies["old"].step_transition_count += 1
    groups.pool.free["u9"] = _unit("u9")
    del groups.pool.user_leased["u3"]

    snapshot.restore(groups, executor)
    assert runtime_signature(groups, executor) == before


def test_restore_keeps_core_objects_and_outer_dicts_and_is_repeatable():
    groups, executor = _runtime()
    pool = groups.pool
    before = runtime_signature(groups, executor)
    snapshot = ReloadSnapshot.capture(groups, executor)
    outer = (groups.groups, executor.strategies, pool.free, pool.user_leased, pool.flow_leased)

    for _round in range(2):
        # A wholly different live state, then restore twice: the snapshot must survive it.
        pool.sync_from_state([_unit("only")])
        groups.groups.clear()
        executor.strategies.clear()
        groups.create_group("round", {}, [])

        snapshot.restore(groups, executor)
        assert groups.pool is pool
        assert groups.groups is outer[0]
        assert executor.strategies is outer[1]
        assert pool.free is outer[2]
        assert pool.user_leased is outer[3]
        assert pool.flow_leased is outer[4]
        assert runtime_signature(groups, executor) == before


def test_live_mutation_of_nested_buckets_does_not_pollute_the_snapshot():
    groups, executor = _runtime()
    before = runtime_signature(groups, executor)
    snapshot = ReloadSnapshot.capture(groups, executor)

    groups.pool.flow_leased["busy"].clear()
    groups.pool.free.clear()
    groups.pool.user_leased.clear()
    groups.groups.clear()
    executor.strategies.clear()

    restore: Callable[[GroupManager, FlowRuntimeExecutor], object] = snapshot.restore
    assert restore(groups, executor) is None
    assert runtime_signature(groups, executor) == before
