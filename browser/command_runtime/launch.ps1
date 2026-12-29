#Requires -Version 7.4
param(
    [string]$PythonExe,
    [string]$Sc2Path = $env:SC2PATH,
    [ValidateRange(1,65535)][int]$ApiPort = 8000,
    [ValidateSet('veryeasy','easy','medium','hard','veryhard')][string]$Difficulty = 'medium',
    [switch]$PlanOnly
)
$ErrorActionPreference='Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
if (!$PythonExe) {
    $PythonExe = Join-Path $repo '.venv/Scripts/python.exe'
    if (!(Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
        throw 'Create .venv as described in README.md or supply -PythonExe.'
    }
}
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
if (!$Sc2Path) { $Sc2Path = 'C:\Program Files (x86)\StarCraft II' }
$root = (Resolve-Path -LiteralPath $Sc2Path).Path
$version = Get-ChildItem -LiteralPath (Join-Path $root 'Versions') -Directory |
    Where-Object Name -Match '^Base\d+$' | Sort-Object { [int]$_.Name.Substring(4) } -Descending |
    Select-Object -First 1
if (!$version) {throw 'No installed SC2 version found'}
$exe = (Resolve-Path -LiteralPath (Join-Path $version.FullName 'SC2_x64.exe')).Path
$directives = if ($env:SC2_DIRECTIVES) { $env:SC2_DIRECTIVES } else { 'confirm' }
if ($directives -notin @('off','preview','confirm')) {throw 'Invalid SC2_DIRECTIVES'}
$argv = @('-B','-u','-m','browser.command_runtime','--service','--no-browser','--port',[string]$ApiPort,
          '--map','AcropolisLE','--race','terran','--opponent-race','zerg','--difficulty',$Difficulty,
          '--strategy-ref','sustain_push','--group-type-ref','terran/marine','--macro','--game-seconds','0',
          '--directives',$directives)
if ($PlanOnly) { Write-Output ($argv -join ' '); return }
if (Get-Process -Name 'SC2_x64','SC2' -ErrorAction SilentlyContinue) {throw 'Close the existing SC2 client first. It was left untouched.'}
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $ApiPort) {throw "Port $ApiPort is busy"}
$socket = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
$socket.Start()
$port = $socket.LocalEndpoint.Port
$socket.Stop()
if ($port -eq $ApiPort) {throw 'Port collision. Start again.'}
$dir = (New-Item -ItemType Directory -Path (Join-Path $repo ('artifacts/command-' + [Guid]::NewGuid().ToString('N')))).FullName
$temp = (New-Item -ItemType Directory -Path (Join-Path $dir 'temp')).FullName
$client=$null
$backend=$null
try {
    $argsSC2 = @('-listen','127.0.0.1','-port',[string]$port,'-displayMode','0','-dataDir',('"' + $root + '"'),'-tempDir',('"' + $temp + '"'))
    $client = Start-Process -FilePath $exe -ArgumentList $argsSC2 -WindowStyle Hidden -PassThru -WorkingDirectory (Join-Path $root 'Support64') -Environment @{TEMP=$temp;TMP=$temp}
    $clock=[Diagnostics.Stopwatch]::StartNew()
    do {
        if ($client.HasExited) {throw "SC2 exited early ($($client.ExitCode))"}
        if ($clock.Elapsed.TotalSeconds -gt 45) {throw 'SC2 startup timed out'}
        Start-Sleep -Milliseconds 400
        $listening = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
    } until ($listening.Count)
    if ($listening.Count -ne 1 -or $listening[0].OwningProcess -ne $client.Id -or $listening[0].LocalAddress -ne '127.0.0.1') {
        throw 'Refusing to connect to an unrelated client'
    }
    $envs = @{TEMP=$temp;TMP=$temp;SC2_EXTERNAL_PORT=[string]$port;SC2PATH=$root;PYTHONDONTWRITEBYTECODE='1';PYTHONIOENCODING='utf-8'}
    Write-Host "http://127.0.0.1:$ApiPort/static/command/index.html  Logs $dir"
    $backend = Start-Process -FilePath $PythonExe -ArgumentList $argv -WorkingDirectory $repo -WindowStyle Hidden -PassThru -Environment $envs -RedirectStandardOutput (Join-Path $dir 'stdout.log') -RedirectStandardError (Join-Path $dir 'stderr.log')
    while (!$backend.WaitForExit(500)) {
        if ($client.HasExited) {
            Write-Warning 'SC2 closed. Exit the service in the page before starting a new client.'
            $backend.WaitForExit()
        }
    }
    if ($backend.ExitCode -ne 0) {throw "Agent exited with $($backend.ExitCode). See $dir"}
} finally {
    if ($backend -and !$backend.HasExited) { $backend.Kill($true); $null=$backend.WaitForExit(6000) }
    if ($client -and !$client.HasExited) { $client.Kill(); $null=$client.WaitForExit(6000) }
}
