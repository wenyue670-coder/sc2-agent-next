"""B8: an exception from the submission gate must roll the assembly back, not half-apply it."""

from __future__ import annotations

from unittest import mock

from flow.editor import FlowEditor
from flow.schemas import FlowAssembly
from game import GameCatalog
from mechanics import get_mechanics


def _editor() -> FlowEditor:
    return FlowEditor(FlowAssembly(id="a", race="terran"), GameCatalog.load_all(), get_mechanics("terran"))


def test_gate_exception_restores_the_previous_assembly() -> None:
    editor = _editor()
    before = editor.assembly.model_dump_json()
    with mock.patch.object(editor.gate, "submit", side_effect=RuntimeError("gate exploded")):
        result = editor.apply_patch(
            {"op": "create_group", "spec": {"group_id": "g1", "composition": {"terran/scv": 1}}}
        )
    assert result.ok is False
    assert "gate exploded" in " ".join(result.errors)
    assert editor.assembly.model_dump_json() == before
