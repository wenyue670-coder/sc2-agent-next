# P0-0 real-machine baseline using an EXTERNAL SC2 process.
#
# Why: in this environment Python-launched SC2 exits immediately (536936448 /
# 0x20010000), while SC2 started via Start-Process works and its WebSocket is reachable.
# This script starts SC2 itself, waits for its API port, then runs each e2e tool through
# tools/run_with_external_sc2.py (which only connects, does not launch).
#
# Run in a normal PowerShell:
#   powershell -ExecutionPolicy Bypass -File scripts/run_p00_external.ps1
#
# Produces artifacts/c1-baseline-<date>-<step>.log with exit/sha256, and finally regenerates
# docs/STATUS.md so the newest real-machine evidence is recorded.

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Sc2Base = if ($env:SC2PATH) { $env:SC2PATH } else { "C:\Program Files (x86)\StarCraft II" }
$env:SC2PATH = $Sc2Base
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Error "missing venv python: $Python"
    exit 1
}

function Get-LatestSc2Exe {
    $versions = Get-ChildItem (Join-Path $Sc2Base "Versions") -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^Base(\d+)$' }
    $latest = $versions | Sort-Object { [int]($_.Name -replace '^Base', '') } -Descending | Select-Object -First 1
    if (-not $latest) { throw "no SC2 version directory under $Sc2Base\Versions" }
    $exe = Join-Path $latest.FullName "SC2_x64.exe"
    if (-not (Test-Path $exe)) { throw "missing executable: $exe" }
    return $exe
}

function Get-FreePort {
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
    $listener.Stop()
    return $port
}

$Sc2Exe = Get-LatestSc2Exe
Write-Host "SC2 executable: $Sc2Exe"
New-Item -ItemType Directory -Path (Join-Path $Root "artifacts") -Force | Out-Null
$Date = Get-Date -Format "yyyyMMdd-HHmmss"
$Results = @()

function Invoke-ExternalSc2Step {
    param([string]$Name, [string]$Tool, [string[]]$Arguments)
    $Log = Join-Path $Root "artifacts\c1-baseline-$Date-$Name.log"
    $Port = Get-FreePort
    $TempDir = Join-Path $env:TEMP ("sc2-p00-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
    Write-Host ""
    Write-Host "== $Name (port $Port) =="
    $sc2 = Start-Process -FilePath $Sc2Exe -PassThru -WorkingDirectory (Join-Path $Sc2Base "Support64") -ArgumentList @(
        "-listen", "127.0.0.1", "-port", "$Port", "-dataDir", $Sc2Base, "-tempDir", $TempDir,
        "-displayMode", "0", "-verbose"
    )
    $deadline = (Get-Date).AddSeconds(60)
    $listening = $false
    while ((Get-Date) -lt $deadline) {
        if ($sc2.HasExited) { break }
        if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
            $listening = $true
            break
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $listening) {
        Write-Warning "${Name}: external SC2 did not listen on $Port"
        "external SC2 failed to listen on port $Port" | Tee-Object -FilePath $Log
        $Code = 2
    } else {
        $env:SC2_EXTERNAL_PORT = "$Port"
        & $Python "tools/run_with_external_sc2.py" $Tool @Arguments 2>&1 | Tee-Object -FilePath $Log
        $Code = $LASTEXITCODE
        $env:SC2_EXTERNAL_PORT = $null
    }
    $Sha = (Get-FileHash $Log -Algorithm SHA256).Hash
    "exit=$Code sha256=$Sha log=$Log" | Tee-Object -FilePath $Log -Append | Out-Null
    $script:Results += [pscustomobject]@{ Step = $Name; Exit = $Code; Sha256 = $Sha; Log = $Log }
    if (-not $sc2.HasExited) { Stop-Process -Id $sc2.Id -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    if ($Code -ne 0) { Write-Warning "$Name failed with exit code $Code" }
}

Invoke-ExternalSc2Step "terran-e2e" "tools/e2e_real.py" @("15", "--strategy-ref", "worker_rush", "--race", "terran", "--map", "AcropolisLE")
Invoke-ExternalSc2Step "protoss-e2e" "tools/e2e_real.py" @("15", "--strategy-ref", "worker_rush", "--race", "protoss", "--map", "AcropolisLE")
Invoke-ExternalSc2Step "zerg-e2e" "tools/e2e_real.py" @("15", "--strategy-ref", "worker_rush", "--race", "zerg", "--map", "AcropolisLE")
Invoke-ExternalSc2Step "terran-worker-rush" "tools/e2e_worker_rush_target.py" @("20", "--race", "terran", "--map", "AcropolisLE")
Invoke-ExternalSc2Step "terran-events" "tools/e2e_events_real.py" @("30", "--race", "terran", "--map", "AcropolisLE")

Write-Host ""
Write-Host "=== P0-0 (external SC2) summary ==="
$Results | Format-Table -AutoSize | Out-String | Write-Host
Write-Host "Regenerating docs/STATUS.md from the newest artifact ..."
& $Python "tools/gen_status.py"

$Failures = @($Results | Where-Object { $_.Exit -ne 0 })
if ($Failures.Count -gt 0) {
    Write-Warning "$($Failures.Count) / $($Results.Count) steps failed"
    exit 1
}
Write-Host "P0-0 baseline OK: $($Results.Count) / $($Results.Count) steps passed."
