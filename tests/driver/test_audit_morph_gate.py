"""A rejected native morph ability must not still reach the command buffer."""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from driver import real_game_port
from game.events import Intent
from tests.support.repair_fixtures import CATALOG


def test_rejected_morph_records_error_without_submitting_native_command():
    ability = pytest.importorskip("sc2.ids.ability_id").AbilityId
    source = ast.parse(Path(real_game_port.__file__).read_text(encoding="utf-8"))
    method = next(n for n in ast.walk(source) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_apply_intent")
    env = {**vars(real_game_port), "catalog": CATALOG}
    # Policy is checked independently in existing contract tests; this exercises
    # the actual method body without booting a native BotAI client.
    env["resolve_command"] = lambda *args: {}
    exec(compile(ast.Module(body=[method], type_ignores=[]), "<driver morph gate>", "exec"), env)
    submitted, errors = [], []

    class Unit:
        tag = 1
        type_id = SimpleNamespace(name="ZERGLING")

        def __call__(self, *args):
            return args

    class Bot:
        units = [Unit()]
        structures = []
        policy = None

        async def get_available_abilities(self, units):
            return [[ability.MOVE_MOVE, ability.STOP_STOP]]

        def _report_apply_error(self, intent, message):
            errors.append(message)

        def _target_unit(self, target):
            return None

        def do(self, command):
            submitted.append(command)

    task = env["_apply_intent"](Bot(), Intent(kind="morph", type_ref="zerg/baneling", unit_refs=("1",)))
    with pytest.raises(StopIteration):
        task.send(None)
    assert len(errors) == 1
    assert submitted == []
