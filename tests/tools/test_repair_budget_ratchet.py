"""T28: unit tests for the explicit-baseline budget ratchet tool."""

from __future__ import annotations

import pytest

from tools import check_budget_ratchet as ratchet

BASE_SOURCE = """
BUDGETS: dict[str, int] = {
    "core/a.py": 10,
    "core/b.py": 20,
}
"""

CURRENT_SOURCE = """
BUDGETS: dict[str, int] = {
    "core/a.py": 10,
}
"""


def test_parse_budgets_uses_ast_and_never_executes_baseline_source() -> None:
    source = "raise RuntimeError('must not execute')\n" + BASE_SOURCE
    budgets = ratchet.parse_budgets_source(source, label="base")
    assert budgets == {"core/a.py": 10, "core/b.py": 20}


def test_lowering_a_budget_passes() -> None:
    assert (
        ratchet.compare_budgets({"core/a.py": 10}, {"core/a.py": 9}, existing_files={"core/a.py"}, base_ref="base")
        == []
    )


def test_raising_a_budget_fails() -> None:
    problems = ratchet.compare_budgets(
        {"core/a.py": 10}, {"core/a.py": 11}, existing_files={"core/a.py"}, base_ref="base"
    )
    assert problems and "core/a.py" in problems[0] and "raised" in problems[0]


def test_dropping_a_live_entry_fails() -> None:
    problems = ratchet.compare_budgets({"core/a.py": 10}, {}, existing_files={"core/a.py"}, base_ref="base")
    assert problems and "core/a.py" in problems[0]


def test_removing_an_entry_for_a_deleted_file_is_allowed() -> None:
    assert ratchet.compare_budgets({"core/gone.py": 5}, {}, existing_files=set(), base_ref="base") == []


def test_base_ref_is_required_and_never_guessed() -> None:
    with pytest.raises(SystemExit):
        ratchet.main([])


def test_cli_uses_controlled_git_output(monkeypatch, capsys) -> None:
    monkeypatch.setattr(ratchet, "_git_show", lambda ref: BASE_SOURCE)
    monkeypatch.setattr(ratchet, "_current_source", lambda: CURRENT_SOURCE)
    monkeypatch.setattr(ratchet, "_existing_files", lambda paths: {"core/a.py"})
    code = ratchet.main(["--base", "deadbeef"])
    output = capsys.readouterr()
    assert code == ratchet.EXIT_OK
    assert "deadbeef" in output.out


def test_cli_reports_a_violation_with_nonzero_exit(monkeypatch, capsys) -> None:
    monkeypatch.setattr(ratchet, "_git_show", lambda ref: BASE_SOURCE)
    monkeypatch.setattr(ratchet, "_current_source", lambda: "BUDGETS: dict[str, int] = {'core/a.py': 11}")
    monkeypatch.setattr(ratchet, "_existing_files", lambda paths: set(paths))
    code = ratchet.main(["--base", "deadbeef"])
    captured = capsys.readouterr()
    assert code == ratchet.EXIT_VIOLATION
    assert "core/a.py" in captured.err


def test_cli_reports_git_errors_without_traceback(monkeypatch, capsys) -> None:
    def boom(ref: str) -> str:
        raise RuntimeError("git show failed: unknown ref")

    monkeypatch.setattr(ratchet, "_git_show", boom)
    code = ratchet.main(["--base", "no-such-ref"])
    captured = capsys.readouterr()
    assert code == ratchet.EXIT_ERROR
    assert "unknown ref" in captured.err
