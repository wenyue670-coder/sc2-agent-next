from types import SimpleNamespace

import pytest

from flow.compiler import CompileError
from flow.ir import FlowIR, StepIR
from runtime.executor import FlowRuntimeExecutor
from runtime.flow_reload import FlowReloader, FlowReloadError
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool
from tests.support.repair_fixtures import runtime_signature, unit


def setup_runtime():
    pool = UnitPool()
    pool.sync_from_state([unit()])
    groups = GroupManager(pool)
    groups.create_group("busy", {}, [])
    executor = FlowRuntimeExecutor(groups)
    ir = FlowIR(
        initial_step="s",
        steps=[StepIR("s", {}, [])],
        group_slots=[{"name": "main", "bound_group_id": "busy"}],
    )
    executor.attach("old", ir, ["busy"])

    def ensure(gid):
        if gid not in groups.groups:
            groups.create_group_from_pool(gid, {"terran/marine": {"min": 1, "target": 1, "max": 1}})

    return groups, executor, ensure


def assembly(bindings):
    return SimpleNamespace(strategy_instances=[SimpleNamespace(instance_id="new", bindings=bindings)])


def test_preflight_failure_restores_pool_groups_and_strategy():
    groups, executor, ensure = setup_runtime()
    before = runtime_signature(groups, executor)
    identities = (
        groups.groups,
        executor.strategies,
        groups.pool.free,
        groups.pool.user_leased,
        groups.pool.flow_leased,
    )
    loader = FlowReloader(
        groups=groups,
        executor=executor,
        compile_assembly=lambda _: [FlowIR()],
        ensure_group=ensure,
    )
    with pytest.raises(FlowReloadError):
        loader.reload(assembly({"main": "new_group", "extra": "busy"}))
    assert runtime_signature(groups, executor) == before
    assert all(
        a is b
        for a, b in zip(
            identities,
            (
                groups.groups,
                executor.strategies,
                groups.pool.free,
                groups.pool.user_leased,
                groups.pool.flow_leased,
            ),
            strict=True,
        )
    )


def test_partially_applied_attach_failure_also_restores_created_group(monkeypatch):
    groups, executor, ensure = setup_runtime()
    before = runtime_signature(groups, executor)
    identities = (
        groups.groups,
        executor.strategies,
        groups.pool.free,
        groups.pool.user_leased,
        groups.pool.flow_leased,
    )
    original = executor.attach

    def attach_then_fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected after mutation")

    monkeypatch.setattr(executor, "attach", attach_then_fail)
    new_ir = FlowIR(
        initial_step="s",
        steps=[StepIR("s", {}, [])],
        group_slots=[{"name": "main", "bound_group_id": "new_group"}],
    )
    loader = FlowReloader(
        groups=groups,
        executor=executor,
        compile_assembly=lambda _: [new_ir],
        ensure_group=ensure,
    )
    with pytest.raises(FlowReloadError):
        loader.reload(assembly({"main": "new_group"}))
    assert runtime_signature(groups, executor) == before
    assert all(
        a is b
        for a, b in zip(
            identities,
            (
                groups.groups,
                executor.strategies,
                groups.pool.free,
                groups.pool.user_leased,
                groups.pool.flow_leased,
            ),
            strict=True,
        )
    )


def outer_tables(groups, executor):
    pool = groups.pool
    return (groups.groups, executor.strategies, pool.free, pool.user_leased, pool.flow_leased)


def assert_outer_identities(outer, groups, executor):
    current = outer_tables(groups, executor)
    assert all(a is b for a, b in zip(outer, current, strict=True))


def test_compile_failure_rolls_back_even_callback_side_effects():
    groups, executor, ensure = setup_runtime()
    before = runtime_signature(groups, executor)
    outer = outer_tables(groups, executor)
    pool = groups.pool

    def compile_with_side_effect(_assembly):
        # Nothing may escape the transaction, even when a callback mutates before raising.
        groups.create_group("compile_side_effect", {}, [])
        executor.strategies.clear()
        raise CompileError(["compile failed"])

    loader = FlowReloader(
        groups=groups,
        executor=executor,
        compile_assembly=compile_with_side_effect,
        ensure_group=ensure,
    )
    with pytest.raises(CompileError):
        loader.reload(assembly({"main": "new_group"}))
    assert runtime_signature(groups, executor) == before
    assert groups.pool is pool
    assert_outer_identities(outer, groups, executor)


def test_second_ensure_group_failure_restores_the_first_created_group():
    groups, executor, ensure = setup_runtime()
    before = runtime_signature(groups, executor)
    outer = outer_tables(groups, executor)

    def ensure_then_fail(gid):
        ensure(gid)
        if gid == "second":
            raise RuntimeError("ensure failed")

    loader = FlowReloader(
        groups=groups,
        executor=executor,
        compile_assembly=lambda _: [FlowIR()],
        ensure_group=ensure_then_fail,
    )
    with pytest.raises(RuntimeError):
        loader.reload(assembly({"main": "first", "extra": "second"}))
    assert runtime_signature(groups, executor) == before
    assert_outer_identities(outer, groups, executor)
