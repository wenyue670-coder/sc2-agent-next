# One isolated local SC2 computer match. The caller supplies the model via env or file relay.
param(
    [Parameter(Mandatory)][ValidateSet('reinforce','adjust','local','command','campaign')][string]$Scenario,
    [Parameter(Mandatory)][string]$OutputDir,
    [string]$PythonExe = (Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'),
    [string]$RelayModel = '',
    [string]$Gguf = '',
    [string]$LlamaServer = '',
    [string]$OpeningHistory = '',
    [ValidateRange(0,2147483647)][int]$Seed = 0,
    [switch]$Realtime,
    [switch]$FieldReview,
    [switch]$Dynamic,
    [switch]$TacticalPlans,
    [ValidateSet('local','steady','tech','tactics','campaign')][string]$CombinedArms,
    [ValidateSet('terran','zerg','protoss')][string]$Opponent='zerg',
    [ValidateSet('AcropolisLE','DiscoBloodbathLE','EphemeronLE','ThunderbirdLE','TritonLE','WintersGateLE','WorldofSleepersLE')][string]$MapName = 'AcropolisLE',
    [ValidateRange(380,1800)][int]$Seconds = 780,
    [ValidateSet('easy','medium','hard','harder')][string]$Difficulty = 'easy'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
$OutputDir = [IO.Path]::GetFullPath($OutputDir)
if (Test-Path -LiteralPath $OutputDir) { throw 'Choose a new output directory.' }
if ($Gguf -or $LlamaServer) {
    if (-not $Gguf -or -not $LlamaServer -or $RelayModel -or $Scenario -ne 'campaign' -or $CombinedArms -notin @('tech','tactics','campaign')) { throw 'Choose a local model and server for an appropriate campaign arm.' }
    $Gguf = (Resolve-Path -LiteralPath $Gguf).Path
    $LlamaServer = (Resolve-Path -LiteralPath $LlamaServer).Path
}
if ($Scenario -ne 'local' -and -not $RelayModel -and -not $Gguf -and -not $env:OPENAI_API_KEY) { throw 'No model configured.' }
if (Get-Process -Name SC2_x64 -ErrorAction SilentlyContinue) { throw 'Another SC2 client is already running.' }
$base = if ($env:SC2PATH) { $env:SC2PATH } else { 'C:\Program Files (x86)\StarCraft II' }
$version = Get-ChildItem -LiteralPath (Join-Path $base 'Versions') -Directory |
    Where-Object Name -Match '^Base\d+$' | Sort-Object { [int]($_.Name -replace '^Base', '') } -Descending | Select-Object -First 1
$exe = Join-Path $version.FullName 'SC2_x64.exe'
if (-not (Test-Path -LiteralPath (Join-Path $base ("Maps\" + $MapName + ".SC2Map")))) { throw 'Required map missing.' }
$socket = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
$socket.Start()
$port = $socket.LocalEndpoint.Port
$socket.Stop()
$temp = (New-Item -ItemType Directory -Path (Join-Path $env:TEMP ('sc2-match-' + [guid]::NewGuid().ToString('N')))).FullName
$native = $null
$savedPort = $env:SC2_EXTERNAL_PORT
$savedPath = $env:SC2PATH
try {
    $nativeArgs = @('-listen','127.0.0.1','-port',[string]$port,'-displayMode','0','-dataDir',('"' + $base + '"'),'-tempDir',('"' + $temp + '"'))
    $native = Start-Process -FilePath $exe -ArgumentList $nativeArgs -WorkingDirectory (Join-Path $base 'Support64') -WindowStyle Hidden -PassThru
    $deadline = (Get-Date).AddSeconds(55)
    do {
        if ($native.HasExited) { throw "SC2 exited during startup ($($native.ExitCode))." }
        $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        if ($listener) { break }
        Start-Sleep -Milliseconds 300
    } while ((Get-Date) -lt $deadline)
    if (-not $listener -or $listener.OwningProcess -ne $native.Id) { throw 'SC2 did not open its own port.' }
    $env:SC2_EXTERNAL_PORT = [string]$port
    $env:SC2PATH = $base
    $params = @('--case',$Scenario,'--out',$OutputDir,'--seconds',[string]$Seconds,'--difficulty',$Difficulty)
    if ($PSBoundParameters.ContainsKey('Seed')) { $params += @('--seed',$Seed) }
    if ($Realtime) { $params += '--realtime' }
    if ($Dynamic) { $params += '--dynamic' }
    $params += @('--map',$MapName)
    $params += @('--opponent',$Opponent)
    if ($CombinedArms) { $params += @('--combined-arms',$CombinedArms) }
    if ($TacticalPlans) { $params += '--tactical-plans' }
    if ($FieldReview) { $params += '--field-review' }
    if ($OpeningHistory) { $params += @('--opening-history',$OpeningHistory) }
    if ($Gguf) { $params += @('--gguf',$Gguf,'--llama-server',$LlamaServer) }
    if ($RelayModel) { $params += @('--relay-model',$RelayModel) }
    & $PythonExe -B -u (Join-Path $root 'tools\llm_match.py') @params
    if ($LASTEXITCODE -ne 0) { throw "Match failed ($LASTEXITCODE)." }
} finally {
    $env:SC2_EXTERNAL_PORT = $savedPort
    $env:SC2PATH = $savedPath
    if ($null -ne $native -and -not $native.HasExited) {
        Stop-Process -InputObject $native -Force
        $null = $native.WaitForExit(10000)
    }
}
