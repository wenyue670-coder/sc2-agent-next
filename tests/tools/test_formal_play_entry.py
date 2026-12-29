"""Formal external-client entry and resident-service shutdown contracts."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_driver_connects_to_external_client_in_a_fresh_process() -> None:
    script = """
import sc2.sc2process as sp
from driver import RealSc2GamePort
port = RealSc2GamePort()
def check():
    process = sp.SC2Process(port=51123)
    assert process._port == 50321
    assert process._launch().poll() is None
port._run_game = check
port.start()
print('external-connect-only')
"""
    env = dict(os.environ, SC2_EXTERNAL_PORT="50321", PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [sys.executable, "-B", "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert "external-connect-only" in result.stdout


@pytest.mark.parametrize("value", ["0", "65536", "broken"])
def test_external_port_rejects_invalid_values(value: str) -> None:
    script = "from driver import RealSc2GamePort; p = RealSc2GamePort(); p._run_game = lambda: None; p.start()"
    result = subprocess.run(
        [sys.executable, "-B", "-c", script],
        cwd=ROOT,
        env=dict(os.environ, SC2_EXTERNAL_PORT=value),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode != 0
    assert "ValueError: Invalid SC2_EXTERNAL_PORT:" in result.stderr


@pytest.mark.parametrize(
    "settings,enabled", [({}, False), ({"directive_confirm": False}, False), ({"directive_confirm": True}, True)]
)
def test_service_always_reaps_game_child_on_api_shutdown(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, bool], enabled: bool
) -> None:
    import logging
    from types import SimpleNamespace

    from core import game_service

    stopped = []

    class Service:
        def __getattr__(self, name: str):
            return lambda *args, **kwargs: None

        def stop_game(self):
            stopped.append(True)

    service = Service()
    monkeypatch.setattr(game_service, "LiveGameService", lambda **kwargs: service)

    def failed_api(app, **kwargs):
        assert callable(app["directive_commit_handler"]) is enabled
        raise RuntimeError("injected API failure")

    tree = ast.parse((ROOT / "run.py").read_text(encoding="utf-8"))
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_run_service_mode")
    namespace = {
        "Any": object,
        "os": os,
        "SimpleNamespace": SimpleNamespace,
        "LiveProviders": lambda **kwargs: kwargs,
        "create_app": lambda p: p,
        "_open_overlay": lambda: None,
        "_setup_status": lambda: None,
        "_shutdown": lambda: None,
        "logging": logging,
        "uvicorn": SimpleNamespace(run=failed_api),
    }
    exec(compile(ast.Module(body=[func], type_ignores=[]), "run.py", "exec"), namespace)
    args = SimpleNamespace(port=8000, start_now=False, no_browser=True)
    config = SimpleNamespace(model_dump=lambda: settings, strategy_instance_id="main", group_id="main")
    with pytest.raises(RuntimeError, match="injected API failure"):
        entry = namespace["_run_service_mode"]
        assert callable(entry)
        entry(args, config)
    assert stopped == [True]


def test_formal_launcher_plan_is_read_only() -> None:
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-File", str(ROOT / "scripts/play_external.ps1"), "-PlanOnly"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    import json

    plan = json.loads(result.stdout)
    assert plan["starts_client"] is False
    assert plan["entry"] == "main.py play --service"
    assert plan["strategy"] == "sustain_push"


@pytest.mark.parametrize("failure", ["none", "backend", "foreign", "exited"])
def test_launcher_owns_only_its_native_process(tmp_path: Path, failure: str) -> None:
    import json

    harness = r"""
param($Launcher, $PythonExe, $OutputDir, $Failure)
$global:stageAlaunches = 0
$global:stageAstops = @()
$global:stageAbackendArgs = @()
function Get-Process { [CmdletBinding()]param($Name) return @() }
function Get-NetTCPConnection {
    [CmdletBinding()]param($LocalPort, $State)
    if ($global:stageAlaunches -eq 0) { return @() }
    $owner = if ($Failure -eq 'foreign') { 59999 } else { 50001 }
    return [pscustomobject]@{OwningProcess=$owner}
}
function Start-Process {
    [CmdletBinding()]param($FilePath,$ArgumentList,$WorkingDirectory,$WindowStyle,[switch]$PassThru,$Environment,$RedirectStandardOutput,$RedirectStandardError)
    $global:stageAlaunches++
    if ($global:stageAlaunches -eq 2) {
        $global:stageAbackendArgs = $ArgumentList
        if ($Failure -eq 'backend') { throw 'injected backend failure' }
    }
    $p = [pscustomobject]@{Id=(50000+$global:stageAlaunches); HasExited=($global:stageAlaunches -eq 1 -and $Failure -eq 'exited'); ExitCode=0}
    $p | Add-Member ScriptMethod Refresh {}
    $p | Add-Member ScriptMethod WaitForExit { param($timeout) $this.HasExited=$true; return $true }
    return $p
}
function Stop-Process {
    [CmdletBinding()]param($InputObject,[switch]$Force)
    $global:stageAstops += $InputObject.Id
    $InputObject.HasExited = $true
}
$errorText = $null
try { & $Launcher -PythonExe $PythonExe -OutputDir $OutputDir -NoBrowser } catch { $errorText = $_.Exception.Message }
@{launches=$global:stageAlaunches;stops=@($global:stageAstops);backend_args=@($global:stageAbackendArgs);error=$errorText} | ConvertTo-Json -Compress
"""
    script = tmp_path / "harness.ps1"
    script.write_text(harness, encoding="utf-8")
    result = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(script),
            "-Launcher",
            str(ROOT / "scripts/play_external.ps1"),
            "-PythonExe",
            sys.executable,
            "-OutputDir",
            str(tmp_path / "session"),
            "-Failure",
            failure,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=25,
    )
    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout.splitlines()[-1])
    if failure == "none":
        assert observed["error"] is None
        assert observed["launches"] == 2
        assert "--service" in observed["backend_args"]
        assert "--start-now" not in observed["backend_args"]
    else:
        assert observed["error"]
    assert observed["stops"] == ([] if failure == "exited" else [50001])
    session = json.loads((tmp_path / "session/session.json").read_text(encoding="utf-8-sig"))
    assert session["environment_unchanged"] is True


def test_cockpit_start_respects_unlimited_and_explicit_duration() -> None:
    import shutil

    node = shutil.which("node")
    assert node is not None
    script = r"""
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
const calls = [];
globalThis.window = new EventTarget();
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {value:'', textContent:'', addEventListener(event, fn){this[event] = fn;}});
  return elements.get(id);
};
globalThis.seams = {$, toast(){}, escapeHtml:x=>x,
  fetchJSON:async(path, args)=>{ if(args) calls.push(JSON.parse(args.body)); return {ok:true}; },
  describeGameStatus:()=>({canStart:true,canStop:true,text:'ready'}), describePlanApply:()=>({})};
let source = readFileSync(process.argv[1], 'utf8').replace(/^import .*;$/gm, '');
source = 'const {fetchJSON,$,escapeHtml,toast,describeGameStatus,describePlanApply}=globalThis.seams;\n' + source;
const {initPlanning} = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
initPlanning();
$('plan-map-select').value='AcropolisLE';
$('plan-race').value='terran';
$('plan-strategy').value='sustain_push';
for (const [value, expected] of [['',null],['900',900],['1800',1800]]) {
  $('plan-game-seconds').value=value;
  const before=calls.length;
  await $('plan-map-start').click();
  assert.equal(calls.length,before+1);
  assert.equal(calls.at(-1).game_seconds,expected);
  assert.equal(calls.at(-1).strategy_ref,'sustain_push');
}
for (const value of ['0','-1','0.5','abc']) {
  $('plan-game-seconds').value=value;
  const before=calls.length;
  await $('plan-map-start').click();
  assert.equal(calls.length,before, 'invalid duration must not start a game');
}
console.log('real start handler: unlimited, explicit and invalid durations checked');
"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script, str(ROOT / "browser/static/planning.js")],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert 'id="plan-game-seconds"' in (ROOT / "browser/static/index.html").read_text(encoding="utf-8")


def test_resident_child_publishes_actual_game_result() -> None:
    from queue import Queue
    from types import SimpleNamespace

    from core.game_service import run_game_child

    updates: Queue = Queue()
    fake_port = SimpleNamespace(start=lambda: None, last_result="Tie")
    run_game_child({}, updates, Queue(), port_factory=lambda config, sink: fake_port)
    finished = updates.get_nowait()
    assert finished["kind"] == "finished"
    assert finished["payload"]["result"] == "Tie"


def test_finished_game_is_not_left_running_in_cockpit_state() -> None:
    from core.game_service import LiveGameService

    service = LiveGameService()
    service._apply_update({"kind": "state", "payload": {"running": True, "seq": 12, "game_time": 119.8, "units": []}})
    service._apply_update({"kind": "finished", "payload": {"error": None, "result": "Tie"}})
    state = service.state_payload()
    assert state is not None
    assert state["running"] is False
    assert state["result"] == "Tie"
    assert state["seq"] == 12
