import pytest

from flow.atoms import PREDICATE_OPS
from flow.compiler import CompileError, compile_strategy
from flow.schemas import BranchSpec, SlotSpec, StepSpec, StrategySpec
from flow.signatures import ARGUMENT_SPANS


def strategy(node):
    return StrategySpec(
        id="shape",
        group_slots=[SlotSpec(name="main")],
        initial_step="s",
        steps=[
            StepSpec(
                step_id="s",
                branches=[
                    BranchSpec(
                        branch_id="b",
                        when=node,
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            )
        ],
    )


@pytest.mark.parametrize(
    "node",
    [
        {"op": "not", "args": []},
        {"op": ">", "args": [1]},
        {"op": "not", "args": "text"},
        {"op": "arrived", "args": ["main"]},
    ],
)
def test_bad_shape_is_compile_error(node):
    with pytest.raises(CompileError):
        compile_strategy(strategy(node))


def test_valid_shape_still_compiles():
    assert compile_strategy(strategy({"op": "not", "args": [{"op": "const", "args": [False]}]})).initial_step == "s"


def test_signature_table_covers_every_predicate_op():
    assert set(ARGUMENT_SPANS) == set(PREDICATE_OPS)


def test_bad_shape_in_action_operand_is_compile_error():
    spec = StrategySpec(
        id="shape-action",
        group_slots=[SlotSpec(name="main")],
        initial_step="s",
        steps=[
            StepSpec(
                step_id="s",
                branches=[
                    BranchSpec(
                        branch_id="b",
                        when={"op": "const", "args": [True]},
                        do=[
                            {
                                "op": "group_action",
                                "kwargs": {"slot": "main", "type": "terran/marine", "action": "attack_move_to"},
                                "params": {"target": {"op": "not", "args": []}},
                            },
                            {"op": "exit_strategy", "args": ["done", "SAFE"]},
                        ],
                    )
                ],
            )
        ],
    )
    with pytest.raises(CompileError):
        compile_strategy(spec)
