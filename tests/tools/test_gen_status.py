"""The status page must be generated from real gate output, never hand-written."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tools import gen_status
from tools.gen_status import (
    parse_benchmark_summary,
    parse_coverage_summary,
    parse_mypy_summary,
    parse_pytest_summary,
    render_status,
)


def test_parse_pytest_summary_from_real_output_shapes() -> None:
    counts = parse_pytest_summary("829 passed, 3 skipped, 1 warning in 15.10s")
    assert counts == {"passed": 829, "failed": 0, "skipped": 3, "errors": 0}

    counts = parse_pytest_summary("1 failed, 855 passed, 2 skipped, 1 error in 12.0s")
    assert counts == {"passed": 855, "failed": 1, "skipped": 2, "errors": 1}

    counts = parse_pytest_summary("no tests ran in 0.1s")
    assert counts["passed"] == 0


def test_parse_mypy_summary() -> None:
    assert parse_mypy_summary("Success: no issues found in 267 source files") == {"ok": True, "files": 267}
    assert parse_mypy_summary("Found 2 errors in 1 file (checked 3 source files)") == {"ok": False, "files": 1}


def test_parse_coverage_summary_reads_the_total_line() -> None:
    report = "core\\live_pipeline.py 613 100 84%\nTOTAL 5071 667 87%\n"
    assert parse_coverage_summary(report) == 87
    assert parse_coverage_summary("no cov plugin") is None


def test_parse_benchmark_summary() -> None:
    document = {
        "meta": {"games": 20},
        "games": [{"result": "Tie"}],
        "summary": {"winrate": 0.0, "crashes": 0, "apply_errors_total": 7},
    }
    row = parse_benchmark_summary(document)
    assert row == {"games": 20, "winrate": 0.0, "crashes": 0, "apply_errors_total": 7}

    empty = parse_benchmark_summary({"meta": {}, "games": [], "summary": {"winrate": None}})
    assert empty["games"] == 0
    assert empty["winrate"] is None


def test_render_contains_the_gate_numbers_and_known_limits() -> None:
    page = render_status(
        pytest_counts={"passed": 865, "failed": 0, "skipped": 1, "errors": 0},
        mypy={"ok": True, "files": 267},
        ruff={"ok": True, "output": "All checks passed!"},
        ruff_format={"ok": True, "output": "339 files already formatted"},
        git={"head": "abc1234", "dirty": False},
        artifact={"name": "c1-baseline.log", "sha256": "deadbeef"},
        known_limits="- 投影不建模自动运营",
        timestamp="2026-10-18T05:00:00+00:00",
        coverage=87,
        benchmark={
            "name": "e2-baseline.json",
            "games": 20,
            "winrate": 0.0,
            "crashes": 0,
            "apply_errors_total": 7,
            "sha256": "cafebabe",
        },
    )
    assert "865 passed" in page
    assert "0 error" in page
    assert "87%" in page
    assert "c1-baseline.log" in page
    assert "e2-baseline.json" in page
    assert "games=20" in page
    assert "投影不建模自动运营" in page
    assert "自动生成" in page


def test_render_marks_a_dirty_tree_and_missing_artifact() -> None:
    page = render_status(
        pytest_counts={"passed": 1, "failed": 0, "skipped": 0, "errors": 0},
        mypy={"ok": False, "files": 0},
        ruff={"ok": False, "output": "x"},
        ruff_format={"ok": False, "output": "y"},
        git={"head": "abc", "dirty": True},
        artifact=None,
        known_limits="",
        timestamp="now",
    )
    assert "无（artifacts/ 未入库）" in page
    assert "未安装 pytest-cov" in page


def _isolate_status_paths(monkeypatch: pytest.MonkeyPatch, work_dir: Path) -> None:
    monkeypatch.setattr(gen_status, "STATUS_PATH", work_dir / "STATUS.md")
    monkeypatch.setattr(gen_status, "KNOWN_LIMITS_PATH", work_dir / "limits.md")
    monkeypatch.setattr(gen_status, "_latest_artifact", lambda: None)
    monkeypatch.setattr(gen_status, "_latest_benchmark", lambda: None)


def _controlled_gate_run(calls: list[list[str]], mypy_result: tuple[int, str] | None = None):
    def run(command: list[str]) -> tuple[int, str]:
        calls.append(list(command))
        if "mypy" in command:
            return mypy_result if mypy_result is not None else (0, "Success: no issues found in 4 source files")
        if "pytest" in command:
            return 0, "1 passed in 0.01s"
        if "ruff" in command:
            return 0, "All checks passed!"
        return 0, ""

    return run


def test_main_keeps_dot_mypy_and_excludes_only_root_artifacts(monkeypatch: pytest.MonkeyPatch, work_dir: Path) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(gen_status, "_run", _controlled_gate_run(calls))
    _isolate_status_paths(monkeypatch, work_dir)

    assert gen_status.main() == 0
    mypy_commands = [command for command in calls if "mypy" in command]
    assert len(mypy_commands) == 1
    assert mypy_commands[0][3:] == [".", "--exclude", "^artifacts/"]
    assert "0 error" in (work_dir / "STATUS.md").read_text(encoding="utf-8")


def test_main_reports_a_failing_mypy_gate(monkeypatch: pytest.MonkeyPatch, work_dir: Path) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        gen_status,
        "_run",
        _controlled_gate_run(calls, mypy_result=(1, "Found 2 errors in 1 file (checked 3 source files)")),
    )
    _isolate_status_paths(monkeypatch, work_dir)

    assert gen_status.main() != 0
    page = (work_dir / "STATUS.md").read_text(encoding="utf-8")
    assert "有错误" in page


def test_real_mypy_command_skips_artifact_envs_but_fails_on_source_errors(
    work_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A minimal local mypy config makes this temporary project its own config root, so the
    # real `--exclude ^artifacts/` is interpreted against the project (as at repo root).
    project = work_dir / "project"
    (project / "tools").mkdir(parents=True)
    (project / "mypy.ini").write_text("[mypy]\n", encoding="utf-8")
    bad = project / "tools" / "bad.py"
    bad.write_text("def broken() -> int:\n    return 'x'\n", encoding="utf-8")
    for name in ("env1", "env2"):
        scripts = project / "artifacts" / name / "Scripts"
        scripts.mkdir(parents=True)
        (scripts / "portserver.py").write_text("VALUE = 1\n", encoding="utf-8")

    calls: list[list[str]] = []

    def real_mypy_run(command: list[str]) -> tuple[int, str]:
        calls.append(list(command))
        if "mypy" in command:
            completed = subprocess.run(
                command,
                cwd=project,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            return completed.returncode, (completed.stdout or "") + (completed.stderr or "")
        if "pytest" in command:
            return 0, "1 passed in 0.01s"
        if "ruff" in command:
            return 0, "All checks passed!"
        return 0, ""

    monkeypatch.setattr(gen_status, "_run", real_mypy_run)
    _isolate_status_paths(monkeypatch, work_dir)

    assert gen_status.main() != 0
    assert "有错误" in (work_dir / "STATUS.md").read_text(encoding="utf-8")
    mypy_commands = [command for command in calls if "mypy" in command]
    assert mypy_commands and mypy_commands[0][-2:] == ["--exclude", "^artifacts/"]

    bad.write_text("def fine() -> int:\n    return 1\n", encoding="utf-8")
    assert gen_status.main() == 0
    assert "0 error" in (work_dir / "STATUS.md").read_text(encoding="utf-8")
