"""T26A: exercise validation with destructive and native Python commands intercepted."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify_clean_env.ps1"
CONSTRAINTS = ROOT / "requirements" / "constraints-win-py312.txt"
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell gate validation")


def _ps_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _probe(tmp_path: Path, case: str):
    powershell = shutil.which("powershell")
    assert powershell, "Windows script validation requires Windows PowerShell"
    project = tmp_path / "project"
    scripts = project / "scripts"
    scripts.mkdir(parents=True)
    (project / "artifacts").mkdir()
    destination = scripts / SCRIPT.name
    shutil.copyfile(SCRIPT, destination)
    if case != "missing-constraints":
        (project / "requirements").mkdir()
        shutil.copyfile(CONSTRAINTS, project / "requirements" / CONSTRAINTS.name)

    targets = {
        "dot": ".",
        "absolute-root": str(project),
        "original-venv": ".venv",
        "outside-project": str(tmp_path / "outside"),
        "artifacts-root": "artifacts",
        "dotdot": "artifacts/..",
        "non-venv-data": "artifacts/verify-env-data",
    }
    target = targets.get(case, "artifacts/verify-env-probe")
    if case in {"non-venv-data", "valid-existing"}:
        directory = project / target
        directory.mkdir(parents=True)
        (directory / "important.txt").write_text("must remain untouched", encoding="utf-8")
        if case == "valid-existing":
            (directory / "pyvenv.cfg").write_text("home = review-only\n", encoding="utf-8")

    # Everything the subprocess could address is a fresh test-owned path. The original
    # project is only read to copy its script and constraints; it is never invoked.
    actual_target = (Path(target) if Path(target).is_absolute() else project / target).resolve()
    assert actual_target.is_relative_to(tmp_path.resolve())
    harness = tmp_path / "probe.ps1"
    harness.write_text(
        _HARNESS.replace("__SCRIPT__", _ps_literal(str(destination)))
        .replace("__TARGET__", _ps_literal(target))
        .replace("__FAILED_PROBE__", "$true" if case == "failed-interpreter-probe" else "$false"),
        encoding="utf-8-sig",
    )
    process = subprocess.run(
        [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    events = [
        json.loads(line.split("REVIEW_EVENT:", 1)[1]) for line in process.stdout.splitlines() if "REVIEW_EVENT:" in line
    ]
    results = [
        json.loads(line.split("REVIEW_RESULT:", 1)[1])
        for line in process.stdout.splitlines()
        if "REVIEW_RESULT:" in line
    ]
    assert results or process.returncode != 0, process.stdout + process.stderr
    # The interceptors must stop before a real venv or pip install, or filesystem deletion.
    for marker in project.rglob("important.txt"):
        assert marker.read_text(encoding="utf-8") == "must remain untouched"
    assert not (project / "artifacts/verify-env-probe/Scripts/python.exe").exists()
    return events, results, process


@pytest.mark.parametrize(
    "case", ["dot", "absolute-root", "original-venv", "outside-project", "artifacts-root", "dotdot", "non-venv-data"]
)
def test_unsafe_venv_targets_are_rejected_before_mutation(tmp_path, case):
    events, results, process = _probe(tmp_path, case)
    assert events == [], f"{case} reached a mutation: {events}\n{process.stdout}\n{process.stderr}"
    assert process.returncode != 0 or results[-1]["status"] == "error"


def test_locked_platform_missing_constraints_fails_before_mutation(tmp_path):
    events, results, process = _probe(tmp_path, "missing-constraints")
    assert events == [], f"missing constraints silently reached installation: {events}\n{process.stdout}"
    assert process.returncode != 0 or results[-1]["status"] == "error"


def test_failed_interpreter_probe_is_rejected_before_mutation(tmp_path):
    events, results, process = _probe(tmp_path, "failed-interpreter-probe")
    assert events == [], f"failed interpreter probe reached a mutation: {events}\n{process.stdout}"
    assert process.returncode != 0 or results[-1]["status"] == "error"


@pytest.mark.parametrize("case,expected", [("valid-new", "venv"), ("valid-existing", "delete")])
def test_a_valid_managed_environment_reaches_the_intercepted_operation(tmp_path, case, expected):
    events, _results, process = _probe(tmp_path, case)
    assert [event["operation"] for event in events] == [expected], process.stdout + process.stderr


_HARNESS = r"""
$ErrorActionPreference = "Stop"
$global:ReviewProbeFailed = __FAILED_PROBE__
function ReviewPython {
    if ($args.Count -ge 1 -and $args[0] -eq "-c") {
        if ($global:ReviewProbeFailed) { $global:LASTEXITCODE = 1 } else { $global:LASTEXITCODE = 0 }
        '{"version":[3,12,14],"platform":"win32","implementation":"cpython","executable":"review-only"}'
        return
    }
    if ($args.Count -ge 2 -and $args[0] -eq "-m" -and $args[1] -eq "venv") {
        Write-Host ('REVIEW_EVENT:' + (@{operation="venv"; target=[string]$args[2]} | ConvertTo-Json -Compress))
        throw "REVIEW_STOP_BEFORE_VENV_CREATION"
    }
    throw "Unexpected Python call in validation probe"
}
function Remove-Item {
    [CmdletBinding()]
    param(
        [Parameter(Position=0)][string]$Path,
        [string]$LiteralPath,
        [switch]$Recurse,
        [switch]$Force
    )
    $target = if ($LiteralPath) { $LiteralPath } else { $Path }
    Write-Host ('REVIEW_EVENT:' + (@{operation="delete"; target=[System.IO.Path]::GetFullPath($target)} | ConvertTo-Json -Compress))
    throw "REVIEW_STOP_BEFORE_DELETE"
}
try {
    & __SCRIPT__ -PythonExe ReviewPython -VenvDir __TARGET__
    Write-Host ('REVIEW_RESULT:' + (@{status="returned"} | ConvertTo-Json -Compress))
} catch {
    Write-Host ('REVIEW_RESULT:' + (@{status="error"; message=$_.Exception.Message} | ConvertTo-Json -Compress))
}
"""
