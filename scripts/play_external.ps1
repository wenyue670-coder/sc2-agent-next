#Requires -Version 7.4
param(
    [string]$PythonExe = '',
    [string]$Sc2Path = '',
    [string]$Map = 'AcropolisLE',
    [string]$Difficulty = 'medium',
    [int]$ApiPort = 8000,
    [int]$ClientPort = 50321,
    [int]$GameSeconds = 0,
    [string]$OutputDir = '',
    [switch]$NoBrowser,
    [switch]$StartNow,
    [switch]$PlanOnly
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$repo = Split-Path -Parent $PSScriptRoot
if ($PlanOnly) {
    @{ starts_client = $false; entry = 'main.py play --service'; strategy = 'sustain_push'; api_port = $ApiPort; client_port = $ClientPort } | ConvertTo-Json
    return
}
if ($ApiPort -lt 1 -or $ApiPort -gt 65535 -or $ClientPort -lt 1 -or $ClientPort -gt 65535 -or $ApiPort -eq $ClientPort) { throw 'Choose two different valid local ports' }
if (-not $PythonExe) { $PythonExe = Join-Path $repo '.venv/Scripts/python.exe' }
if (-not $Sc2Path) { $Sc2Path = if ($env:SC2PATH) { $env:SC2PATH } else { 'C:\Program Files (x86)\StarCraft II' } }
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
$Sc2Path = (Resolve-Path -LiteralPath $Sc2Path).Path
$version = Get-ChildItem -LiteralPath (Join-Path $Sc2Path 'Versions') -Directory | Where-Object Name -Match '^Base\d+$' | Sort-Object { [int]($_.Name -replace '^Base', '') } -Descending | Select-Object -First 1
if (-not $version) { throw 'No installed SC2 version found' }
$exe = Join-Path $version.FullName 'SC2_x64.exe'
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'SC2 executable missing' }
if (@(Get-Process SC2_x64 -ErrorAction SilentlyContinue).Count) { throw 'An existing SC2 client is running; leave it untouched and close it before this launcher' }
function Get-Listeners([int]$Port) {
    try { @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop) }
    catch {
        if ($_.FullyQualifiedErrorId -eq 'CmdletizationQuery_NotFound,Get-NetTCPConnection' -and $_.CategoryInfo.Category -eq [Management.Automation.ErrorCategory]::ObjectNotFound) { return @() }
        throw
    }
}
foreach ($port in @($ApiPort, $ClientPort)) { if (@(Get-Listeners $port).Count) { throw "Port $port is already in use; its owner is left untouched" } }
if (-not $OutputDir) { $OutputDir = Join-Path $repo ('artifacts/play-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 6)) }
$OutputDir = [IO.Path]::GetFullPath($OutputDir)
if (Test-Path -LiteralPath $OutputDir) { throw 'Output directory already exists; no overwrite' }
$null = New-Item -ItemType Directory -Path $OutputDir
$temp = Join-Path $OutputDir 'client-temp'
$null = New-Item -ItemType Directory -Path $temp
$native = $null
$backend = $null
$result = @{ started = $false; listener = $false; native_pid = $null; backend_pid = $null; cleanup_error = $null; backend_exit = $null; output = $OutputDir }
$savedEnv = @{ TEMP = $env:TEMP; TMP = $env:TMP; EXTERNAL = $env:SC2_EXTERNAL_PORT }
function Write-Session { $result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $OutputDir 'session.json') -Encoding utf8 }
try {
    $nativeArgs = @('-listen', '127.0.0.1', '-port', [string]$ClientPort, '-displayMode', '0', '-dataDir', ('"' + $Sc2Path + '"'), '-tempDir', ('"' + $temp + '"'))
    # This is the interactive client the player will use; the backend stays hidden.
    $result.native_path = $exe
    $result.native_arguments = $nativeArgs
    $native = Start-Process -FilePath $exe -ArgumentList $nativeArgs -WorkingDirectory (Join-Path $Sc2Path 'Support64') -WindowStyle Normal -PassThru -Environment @{ TEMP = $temp; TMP = $temp } -RedirectStandardOutput (Join-Path $OutputDir 'native-stdout.log') -RedirectStandardError (Join-Path $OutputDir 'native-stderr.log')
    $result.started = $true
    $result.native_pid = $native.Id
    Write-Session
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt 45) {
        $native.Refresh()
        if ($native.HasExited) { throw "Owned SC2 exited before listening (native exit $($native.ExitCode))" }
        $listeners = @(Get-Listeners $ClientPort)
        if ($listeners.Count) {
            if (@($listeners | Where-Object OwningProcess -ne $native.Id).Count) { throw 'Listener belongs to a different process' }
            $result.listener = $true
            break
        }
        Start-Sleep -Milliseconds 200
    }
    if (-not $result.listener) { throw 'Owned SC2 did not listen within 45 seconds' }
    $argv = @('-B', '-u', ('"' + (Join-Path $repo 'main.py') + '"'), 'play', '--service', '--race', 'terran', '--group-type-ref', 'terran/marine', '--strategy-ref', 'sustain_push', '--macro', '--map', $Map, '--difficulty', $Difficulty, '--port', [string]$ApiPort, '--game-seconds', [string]$GameSeconds)
    if ($NoBrowser) { $argv += '--no-browser' }
    if ($StartNow) { $argv += '--start-now' }
    $backend = Start-Process -FilePath $PythonExe -ArgumentList $argv -WorkingDirectory $repo -WindowStyle Hidden -PassThru -Environment @{ TEMP = $temp; TMP = $temp; SC2_EXTERNAL_PORT = [string]$ClientPort; SC2PATH = $Sc2Path; PYTHONDONTWRITEBYTECODE = '1'; PYTHONIOENCODING = 'utf-8' } -RedirectStandardOutput (Join-Path $OutputDir 'agent-stdout.log') -RedirectStandardError (Join-Path $OutputDir 'agent-stderr.log')
    $result.backend_pid = $backend.Id
    Write-Session
    Write-Host "Cockpit: http://127.0.0.1:$ApiPort  Logs: $OutputDir"
    $clientExitReported = $false
    while (-not $backend.WaitForExit(500)) {
        $native.Refresh()
        if ($native.HasExited -and -not $clientExitReported) { Write-Host 'The game client exited. The cockpit remains available; use its Exit button to close the service.'; $clientExitReported = $true }
    }
    $result.backend_exit = $backend.ExitCode
} catch {
    $result.error = $_.Exception.Message
    throw
} finally {
    if ($null -ne $native) {
        $native.Refresh()
        $result.native_exited_before_cleanup = $native.HasExited
        $result.native_exit_before_cleanup = if ($native.HasExited) { $native.ExitCode } else { $null }
    }
    try {
        if ($null -ne $backend) { $backend.Refresh(); if (-not $backend.HasExited) { Stop-Process -InputObject $backend -Force; $null = $backend.WaitForExit(10000) } }
        if ($null -ne $native) { $native.Refresh(); if (-not $native.HasExited) { Stop-Process -InputObject $native -Force; $null = $native.WaitForExit(10000) } }
    } catch { $result.cleanup_error = $_.Exception.Message }
    $result.environment_unchanged = ($env:TEMP -eq $savedEnv.TEMP -and $env:TMP -eq $savedEnv.TMP -and $env:SC2_EXTERNAL_PORT -eq $savedEnv.EXTERNAL)
    Write-Session
}
if ($result.cleanup_error) { throw $result.cleanup_error }
if ($result.backend_exit -ne 0) { throw "Agent exited with code $($result.backend_exit); see logs" }
