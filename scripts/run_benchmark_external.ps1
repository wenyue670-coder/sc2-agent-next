# E2 baseline with an EXTERNAL SC2 process, one fresh game per process.
#
# Why: on this machine SC2 launched by Python exits immediately (536936448 / 0x20010000),
# while SC2 started via Start-Process works. So this script:
#   1. starts SC2 itself (fresh port + temp dir per game),
#   2. waits for its API port,
#   3. runs one benchmark game through tools/run_with_external_sc2.py,
#   4. merges all finished games into one benchmark JSON after every game
#      (partial progress survives a crash/session end).
#
# Examples:
#   powershell -ExecutionPolicy Bypass -File scripts/run_benchmark_external.ps1 -Games 2 -GameSeconds 120
#   powershell -ExecutionPolicy Bypass -File scripts/run_benchmark_external.ps1 -Games 20 -GameSeconds 420 -Macro
#
# Output: artifacts/bench-games/<date>-game-<n>.json + artifacts/e2-baseline-<date>.json

param(
    [int]$Games = 20,
    [int]$StartAt = 1,
    [string]$Race = "terran",
    [string]$Strategy = "worker_rush",
    [string]$Map = "AcropolisLE",
    [string]$Difficulty = "easy",
    [int]$GameSeconds = 420,
    [switch]$Macro,
    [string]$OutDir = "artifacts\bench-games",
    [string]$FinalOut = ""
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Sc2Base = if ($env:SC2PATH) { $env:SC2PATH } else { "C:\Program Files (x86)\StarCraft II" }
$env:SC2PATH = $Sc2Base
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { Write-Error "missing venv python: $Python"; exit 1 }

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
$Date = Get-Date -Format "yyyyMMdd-HHmmss"
New-Item -ItemType Directory -Path (Join-Path $Root $OutDir) -Force | Out-Null
$LogDir = Join-Path $Root (Join-Path $OutDir "$Date-logs")
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
if (-not $FinalOut) { $FinalOut = "artifacts\e2-baseline-$Date.json" }
$FinalPath = Join-Path $Root $FinalOut
$MacroArgs = if ($Macro) { @("--macro") } else { @() }
$Failures = 0

for ($i = $StartAt; $i -le $Games; $i++) {
    $GameOut = Join-Path $Root (Join-Path $OutDir "$Date-game-$i.json")
    $GameLog = Join-Path $LogDir "game-$i.log"
    if (Test-Path $GameOut) { Write-Host "game $i already exists, skipping"; continue }

    $Port = Get-FreePort
    $TempDir = Join-Path $env:TEMP ("sc2-e2-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
    $StartedAt = Get-Date
    Write-Host ""
    Write-Host "== game $i/$Games (port $Port) =="
    $sc2 = Start-Process -FilePath $Sc2Exe -PassThru -WorkingDirectory (Join-Path $Sc2Base "Support64") -ArgumentList @(
        "-listen", "127.0.0.1", "-port", "$Port", "-dataDir", $Sc2Base, "-tempDir", $TempDir,
        "-displayMode", "0", "-verbose"
    )
    $deadline = (Get-Date).AddSeconds(60)
    $listening = $false
    while ((Get-Date) -lt $deadline) {
        if ($sc2.HasExited) { break }
        if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { $listening = $true; break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $listening) {
        Write-Warning "game ${i}: external SC2 did not listen on $Port"
        $Failures++
        if (-not $sc2.HasExited) { Stop-Process -Id $sc2.Id -Force -ErrorAction SilentlyContinue }
        continue
    }

    $env:SC2_EXTERNAL_PORT = "$Port"
    # Build the argument array explicitly: backtick line continuations in CRLF scripts can
    # leak a newline into the last argument (it did: strategy 'worker_rush\n').
    $BenchArgs = @(
        "tools/benchmark.py", "--games", "1", "--race", $Race, "--strategy-ref", $Strategy,
        "--map", $Map, "--difficulty", $Difficulty, "--game-seconds", "$GameSeconds"
    )
    $BenchArgs += $MacroArgs
    $BenchArgs += @("--out", $GameOut)
    & $Python "tools/run_with_external_sc2.py" @BenchArgs 2>&1 | Tee-Object -FilePath $GameLog
    $Code = $LASTEXITCODE
    $env:SC2_EXTERNAL_PORT = $null
    $Wall = [math]::Round(((Get-Date) - $StartedAt).TotalSeconds, 1)
    if (-not $sc2.HasExited) { Stop-Process -Id $sc2.Id -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2

    if ($Code -ne 0 -or -not (Test-Path $GameOut)) {
        Write-Warning "game $i failed (exit $Code, wall ${Wall}s); log: $GameLog"
        $Failures++
    } else {
        Write-Host "game $i done in ${Wall}s -> $GameOut"
    }

    $Finished = @(Get-ChildItem (Join-Path $Root $OutDir) -File -Filter "$Date-game-*.json" -ErrorAction SilentlyContinue)
    if ($Finished.Count -gt 0) {
        & $Python "tools/benchmark.py" "--merge-dir" $OutDir "--merge-glob" "$Date-game-*.json" "--out" $FinalOut 2>&1 |
            Select-Object -Last 2 | Write-Host
    }
}

Write-Host ""
Write-Host "=== E2 baseline summary ==="
if (Test-Path $FinalPath) {
    Get-Content $FinalPath -Raw | Write-Host
} else {
    Write-Warning "no merged output at $FinalPath"
}
if ($Failures -gt 0) {
    Write-Warning "$Failures game(s) failed; partial results kept under $OutDir"
    exit 1
}
Write-Host "E2 baseline OK: $($Games - $StartAt + 1) games -> $FinalPath"
