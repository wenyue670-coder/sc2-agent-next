"""live_editable must decide whether a reload keeps a running instance (ADR-0013 §hot).

The field existed on ParamSpec from the start and nothing ever read it: bumping min_marines
and repointing the strategy at a different region were treated identically, so AUDIT carried
"热重载会重置所有 Strategy" as an open deviation. Half of that was already false - a reload
preserved step progress - and the other half was this: it preserved it even when it should
not have.
"""

from __future__ import annotations

from flow.compiler import FlowCompiler, compile_strategy
from flow.module_library import BIO_PUSH, load_builtin_strategies
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool


def _executor() -> FlowRuntimeExecutor:
    pool = UnitPool()
    groups = GroupManager(pool)
    groups.create_group("G1", {}, [])
    return FlowRuntimeExecutor(groups)


def _ir(**params: object):  # type: ignore[no-untyped-def]
    return compile_strategy(BIO_PUSH, bindings={"main": "G1"}, params=dict(params), seq=0)


def test_the_compiler_records_which_params_are_hot() -> None:
    hot = _ir().source.get("hot_params")
    assert "min_marines" in hot, "declared live_editable=True"
    assert "target_region" not in hot, "declared live_editable=False"


def test_changing_a_hot_param_keeps_the_instance_running() -> None:
    executor = _executor()
    state = executor.attach("s1", _ir(min_marines=12), ["G1"])
    state.active_step_id = "combat"
    state.step_entry_count = 7

    reloaded = executor.reload_strategy("s1", _ir(min_marines=8), ["G1"])
    assert reloaded.active_step_id == "combat", "a troop-count tweak must not restart the plan"
    assert reloaded.step_entry_count == 7


def test_changing_a_structural_param_resets_the_instance() -> None:
    executor = _executor()
    state = executor.attach("s1", _ir(target_region="enemy_natural"), ["G1"])
    state.active_step_id = "combat"
    state.step_entry_count = 7

    reloaded = executor.reload_strategy("s1", _ir(target_region="enemy_base"), ["G1"])
    assert reloaded.active_step_id != "combat", (
        "re-aiming the strategy and then resuming from the middle of the old plan is the bug"
    )
    assert reloaded.step_entry_count == 1


def test_an_ir_without_hot_params_resets_on_any_change() -> None:
    """Older IRs declare nothing hot, so they keep the previous conservative behaviour."""
    executor = _executor()
    old = _ir(min_marines=12)
    old.source.pop("hot_params", None)
    state = executor.attach("s1", old, ["G1"])
    state.active_step_id = "combat"
    new = _ir(min_marines=8)
    new.source.pop("hot_params", None)
    assert executor.reload_strategy("s1", new, ["G1"]).active_step_id != "combat"


def test_unchanged_params_are_never_structural() -> None:
    executor = _executor()
    state = executor.attach("s1", _ir(min_marines=12, target_region="enemy_natural"), ["G1"])
    state.active_step_id = "combat"
    same = executor.reload_strategy("s1", _ir(min_marines=12, target_region="enemy_natural"), ["G1"])
    assert same.active_step_id == "combat", "recompiling identical params must not reset anything"


def test_compile_assembly_also_carries_hot_params() -> None:
    """The live pipeline reloads through compile_assembly, not compile_strategy."""
    from flow.schemas import FlowAssembly, StrategyInstanceSpec

    library = load_builtin_strategies()
    assembly = FlowAssembly(
        id="a_hot",
        race="terran",
        groups=[],
        strategy_instances=[
            StrategyInstanceSpec(instance_id="s1", strategy_ref=BIO_PUSH.id, bindings={"main": "G1"}, params={})
        ],
    )
    irs = FlowCompiler(library).compile_assembly(assembly)
    assert "min_marines" in (irs[0].source.get("hot_params") or ())
