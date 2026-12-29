"""The Windows desktop entry reuses the owned-client launcher without bootstrapping.

The quarantined batch file is retired. Its former text-only assertions are replaced
by real PowerShell entry/install checks; start.sh keeps its separate contract.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _run(script: Path, *args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["pwsh", "-NoProfile", "-File", str(script), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=40,
    )


def _fixture_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "项目 with spaces"
    (repo / "scripts").mkdir(parents=True)
    (repo / "docs").mkdir()
    (repo / "main.py").write_text("# fixture only\n", encoding="utf-8")
    (repo / "docs/LOCAL_PLAY.md").write_text("操作说明", encoding="utf-8")
    for name in ("install_shortcuts.ps1", "open_cockpit.ps1"):
        shutil.copyfile(ROOT / "scripts" / name, repo / "scripts" / name)
    return repo


def _install(repo: Path, tmp_path: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return _run(
        repo / "scripts/install_shortcuts.ps1",
        "-PythonExe",
        sys.executable,
        "-DesktopDir",
        str(tmp_path / "桌面 with spaces"),
        "-ProgramsDir",
        str(tmp_path / "菜单 with spaces"),
        *extra,
        cwd=tmp_path,
    )


def test_desktop_plan_has_no_files_or_client_side_effects(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    result = _install(repo, tmp_path, "-PlanOnly")
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    assert plan["starts_client"] is False and plan["writes_shortcuts"] is False
    assert len(plan["shortcuts"]) == 4
    assert not (tmp_path / "桌面 with spaces").exists()
    assert not (tmp_path / "菜单 with spaces").exists()
    assert not (repo / "artifacts").exists()
    link = plan["shortcuts"][0]
    assert link["path"].endswith("SC2 指挥舱.lnk")
    assert f'-File "{repo / "scripts/open_cockpit.ps1"}"' in link["arguments"]
    assert f'-PythonExe "{sys.executable}"' in link["arguments"]


def test_invalid_runtime_fails_before_shortcut_creation(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    result = _run(
        repo / "scripts/install_shortcuts.ps1",
        "-PythonExe",
        str(tmp_path / "absent.exe"),
        "-DesktopDir",
        str(tmp_path / "桌面 with spaces"),
        "-ProgramsDir",
        str(tmp_path / "菜单 with spaces"),
    )
    assert result.returncode != 0
    assert not (tmp_path / "桌面 with spaces").exists()
    assert not (tmp_path / "菜单 with spaces").exists()


def test_dependency_probe_failure_stops_install(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    runtime = tmp_path / "broken-runtime.ps1"
    runtime.write_text("exit 7\n", encoding="utf-8")
    result = _run(
        repo / "scripts/install_shortcuts.ps1",
        "-PythonExe",
        str(runtime),
        "-DesktopDir",
        str(tmp_path / "desktop"),
        "-ProgramsDir",
        str(tmp_path / "menu"),
    )
    assert result.returncode != 0
    assert "lacks the required" in result.stderr
    assert not (tmp_path / "desktop").exists() and not (tmp_path / "menu").exists()


def test_real_shortcut_roundtrip_and_repeat_install(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    result = _install(repo, tmp_path)
    assert result.returncode == 0, result.stderr
    installed = json.loads(result.stdout)
    assert installed["installed"] is True and installed["starts_client"] is False
    harness = tmp_path / "read-links.ps1"
    harness.write_text(
        "param($Root)\n$shell=New-Object -ComObject WScript.Shell\n"
        "$rows=@(Get-ChildItem -LiteralPath $Root -Filter '*.lnk' -Recurse | ForEach-Object {\n"
        "$s=$shell.CreateShortcut($_.FullName); @{path=$_.FullName;target=$s.TargetPath;"
        "arguments=$s.Arguments;cwd=$s.WorkingDirectory;style=$s.WindowStyle}})\n"
        "ConvertTo-Json -InputObject $rows\n",
        encoding="utf-8",
    )
    observed = _run(harness, "-Root", str(tmp_path))
    assert observed.returncode == 0, observed.stderr
    links = {r["path"]: r for r in json.loads(observed.stdout)}
    assert len(links) == 4
    for spec in installed["shortcuts"]:
        link = links[spec["path"]]
        assert Path(link["target"]) == Path(spec["target"])
        assert link["arguments"] == spec["arguments"]
        assert Path(link["cwd"]) == repo
        assert link["style"] == 1  # normal, readable window
    assert _install(repo, tmp_path).returncode == 0
    assert not (repo / "artifacts").exists()


def test_foreign_shortcut_is_not_overwritten_or_partially_installed(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    desktop = tmp_path / "桌面 with spaces"
    desktop.mkdir()
    foreign = desktop / "SC2 指挥舱.lnk"
    harness = tmp_path / "foreign.ps1"
    harness.write_text(
        "param($Path)\n$s=New-Object -ComObject WScript.Shell\n$l=$s.CreateShortcut($Path)\n"
        '$l.TargetPath="$env:SystemRoot\\System32\\notepad.exe"\n$l.Save()\n',
        encoding="utf-8",
    )
    assert _run(harness, "-Path", str(foreign)).returncode == 0
    before = foreign.read_bytes()
    result = _install(repo, tmp_path)
    assert result.returncode != 0 and "left untouched" in result.stderr
    assert foreign.read_bytes() == before
    assert not (tmp_path / "菜单 with spaces").exists()


@pytest.mark.parametrize("plan", [False, True])
def test_entry_uses_verified_launcher_and_restores_caller_location(tmp_path: Path, plan: bool) -> None:
    repo = _fixture_repo(tmp_path)
    (repo / "scripts/play_external.ps1").write_text(
        "param($PythonExe,$ApiPort,$ClientPort,$OutputDir,[switch]$NoBrowser,[switch]$PlanOnly)\n"
        "@{python=$PythonExe;api=$ApiPort;client=$ClientPort;output=$OutputDir;"
        "no_browser=[bool]$NoBrowser;plan=[bool]$PlanOnly;cwd=(Get-Location).Path} | ConvertTo-Json -Compress\n",
        encoding="utf-8",
    )
    harness = tmp_path / "invoke-entry.ps1"
    harness.write_text(
        "param($Entry,$PythonExe,$Output,[switch]$Plan)\n"
        "& $Entry -PythonExe $PythonExe -ApiPort 8123 -ClientPort 51321 -OutputDir $Output -NoBrowser -NoPause -PlanOnly:$Plan\n"
        "Write-Output ('restored='+(Get-Location).Path)\n",
        encoding="utf-8",
    )
    args = [
        "-Entry",
        str(repo / "scripts/open_cockpit.ps1"),
        "-PythonExe",
        sys.executable,
        "-Output",
        str(tmp_path / "records with spaces"),
    ]
    if plan:
        args.append("-Plan")
    result = _run(harness, *args, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    payload = next(json.loads(line) for line in result.stdout.splitlines() if line.startswith("{"))
    assert payload["api"] == 8123 and payload["client"] == 51321
    assert payload["no_browser"] is True and payload["plan"] is plan
    assert payload["python"] == sys.executable
    assert Path(payload["cwd"]) == repo
    assert f"restored={tmp_path}" in result.stdout
    assert not (tmp_path / "records with spaces").exists()


def test_entry_reports_launch_error_without_retrying(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    (repo / "scripts/play_external.ps1").write_text("throw 'Port already owned; left untouched'\n", encoding="utf-8")
    result = _run(repo / "scripts/open_cockpit.ps1", "-PythonExe", sys.executable, "-NoPause")
    assert result.returncode == 1
    assert "Port already owned; left untouched" in result.stderr
    assert "未能启动指挥舱" in result.stderr


def test_windows_entry_never_bootstraps_or_weakens_security() -> None:
    for name in ("open_cockpit.ps1", "install_shortcuts.ps1", "play_external.ps1"):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8").lower()
        for forbidden in (
            "executionpolicy",
            "encodedcommand",
            "invoke-expression",
            "pip install",
            "downloadstring",
            "set-mppreference",
        ):
            assert forbidden not in text, (name, forbidden)
    assert not (ROOT / "start.bat").exists()


def test_user_facing_help_no_longer_recommends_the_quarantined_entry() -> None:
    for name in ("app.js", "setup.js", "state.js"):
        text = (ROOT / "browser/static" / name).read_text(encoding="utf-8")
        assert "start.bat" not in text
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "双击 `start.bat`" not in readme
    assert "SC2 指挥舱" in readme


def test_shell_launcher_retains_its_existing_failure_and_step_contracts() -> None:
    text = (ROOT / "start.sh").read_text(encoding="utf-8")
    assert "ensure_sc2path" in text and "SC2PATH" in text and "错误" in text
    numbers = [int(m) for m in re.findall(r"\[(\d)/5\]", text)]
    assert set(numbers) == {1, 2, 3, 4, 5}
    for step in (3, 4, 5):
        assert numbers.count(step) == 1


def test_launcher_check_is_a_read_only_plan() -> None:
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tools/launcher_check.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=40,
    )
    assert result.returncode == 0, result.stderr
    assert "no client started or files created" in result.stdout


def test_source_zip_uses_the_current_entry_without_regenerating_a_batch(tmp_path: Path) -> None:
    import zipfile

    repo = _fixture_repo(tmp_path)
    shutil.copyfile(ROOT / "scripts/package.ps1", repo / "scripts/package.ps1")
    (repo / "README.md").write_text("SC2 指挥舱：先配置已有环境", encoding="utf-8")
    (repo / ".venv").mkdir()
    (repo / ".venv/local-only.txt").write_text("must not ship")
    result = _run(repo / "scripts/package.ps1", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    with zipfile.ZipFile(repo / "dist/sc2_agent_next.zip") as archive:
        names = [name.replace("\\", "/") for name in archive.namelist()]
        assert not any(name.lower().endswith((".bat", ".cmd")) for name in names)
        assert not any(".venv" in name.split("/") for name in names)
        assert any(name.endswith("scripts/open_cockpit.ps1") for name in names)
        guide_name = next(name for name in names if name.endswith("/使用说明.txt"))
        guide = archive.read(guide_name).decode("utf-8-sig")
        assert "SC2 指挥舱" in guide and "不会联网安装" in guide
