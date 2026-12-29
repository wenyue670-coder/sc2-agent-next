# P0-0 real-machine baseline: five runs, one log + sha256 each.
#
# RUN THIS IN A NORMAL PowerShell / terminal, NOT inside a sandboxed or DSH shell.
# Diagnosis on 2026-10-19: in the restricted shell, SC2 launched by Python exits
# immediately with code 536936448 (0x20010000) and burns the websocket wait; the same
# SC2_x64.exe launched via Start-Process (ShellExecute) works and listens. This is a
# process token / job restriction, not a project bug.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts/run_p00_baseline.ps1
#
# Produces artifacts/c1-baseline-<date>-<step>.log with an appended
#   exit=<code> sha256=<hash> log=<path>
# line, prints a summary, and finally regenerates docs/STATUS.md so the newest log/sha
# becomes the "真机证据" entry.

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not $env:SC2PATH) {
    $env:SC2PATH = "C:\Program Files (x86)\StarCraft II"
}

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Error "missing venv python: $Python"
    exit 1
}

New-Item -ItemType Directory -Path (Join-Path $Root "artifacts") -Force | Out-Null
$Date = Get-Date -Format "yyyyMMdd-HHmmss"
$Results = @()

function Invoke-BaselineStep {
    param([string]$Name, [string[]]$Arguments)
    $Log = Join-Path $Root "artifacts\c1-baseline-$Date-$Name.log"
    Write-Host ""
    Write-Host "== $Name =="
    Write-Host "   log: $Log"
    & $Python @Arguments 2>&1 | Tee-Object -FilePath $Log
    $Code = $LASTEXITCODE
    $Sha = (Get-FileHash $Log -Algorithm SHA256).Hash
    "exit=$Code sha256=$Sha log=$Log" | Tee-Object -FilePath $Log -Append | Out-Null
    $script:Results += [pscustomobject]@{ Step = $Name; Exit = $Code; Sha256 = $Sha; Log = $Log }
    if ($Code -ne 0) {
        Write-Warning "$Name failed with exit code $Code (kept log for diagnosis)"
    }
}

# 1-3: three-race worker_rush smoke, including target semantics assertions.
Invoke-BaselineStep "terran-e2e" @("main.py", "e2e", "15", "--strategy-ref", "worker_rush", "--race", "terran", "--map", "AcropolisLE")
Invoke-BaselineStep "protoss-e2e" @("main.py", "e2e", "15", "--strategy-ref", "worker_rush", "--race", "protoss", "--map", "AcropolisLE")
Invoke-BaselineStep "zerg-e2e" @("main.py", "e2e", "15", "--strategy-ref", "worker_rush", "--race", "zerg", "--map", "AcropolisLE")

# 4: worker-rush target semantics with a longer window.
Invoke-BaselineStep "terran-worker-rush" @("main.py", "e2e-worker-rush", "20", "--race", "terran", "--map", "AcropolisLE")

# 5: combat events + attribution.
Invoke-BaselineStep "terran-events" @("main.py", "e2e-events", "30", "--race", "terran", "--map", "AcropolisLE")

Write-Host ""
Write-Host "=== P0-0 summary ==="
$Results | Format-Table -AutoSize | Out-String | Write-Host
Write-Host "logs: artifacts/c1-baseline-$Date-*.log (copied above with sha256)"
Write-Host ""
Write-Host "Regenerating docs/STATUS.md from the newest artifact ..."
& $Python "tools/gen_status.py"

$Failures = @($Results | Where-Object { $_.Exit -ne 0 })
if ($Failures.Count -gt 0) {
    Write-Warning "$($Failures.Count) / $($Results.Count) steps failed; STATUS.md now reflects the latest log, not a PASS claim."
    exit 1
}

Write-Host "P0-0 baseline OK: $($Results.Count) / $($Results.Count) steps passed."
