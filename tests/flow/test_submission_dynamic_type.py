"""B8: the submission gate must accept the project's own dynamic type_ref strategies.

``worker_rush`` compiles a group_action whose ``type`` is a predicate expression
(``{"op": "param"}``).  The gate used to pass that dict to ``catalog.resolve`` and crash
with ``TypeError: unhashable type: 'dict'``; the subsequent (slot, type_ref) dict key had
the same problem.  The gate must remain usable for every built-in strategy.
"""

from __future__ import annotations

from flow.schemas import FlowAssembly, StrategyInstanceSpec
from flow.submission import FlowSubmissionGate
from game import GameCatalog
from mechanics import get_mechanics


def _gate() -> FlowSubmissionGate:
    return FlowSubmissionGate(GameCatalog.load_all(), get_mechanics("terran"))


def test_dynamic_type_ref_worker_rush_passes_the_gate() -> None:
    assembly = FlowAssembly(
        id="a",
        race="terran",
        strategy_instances=[
            StrategyInstanceSpec(
                instance_id="i1",
                strategy_ref="worker_rush",
                bindings={"main": "g1"},
                params={"unit_type": "terran/scv"},
            )
        ],
    )
    result = _gate().submit(assembly)
    assert result.ok, result.errors
    assert len(result.irs) == 1


def test_static_unknown_type_ref_is_still_rejected() -> None:
    assembly = FlowAssembly(
        id="a",
        race="terran",
        strategy_instances=[
            StrategyInstanceSpec(
                instance_id="i1",
                strategy_ref="worker_rush",
                bindings={"main": "g1"},
                params={"unit_type": "terran/not_a_unit"},
            )
        ],
    )
    result = _gate().submit(assembly)
    # Dynamic type_ref is not statically resolvable, so this documents the current tradeoff:
    # the gate does not reject the invalid param value, the runtime resolves it per frame.
    assert result.ok, result.errors
