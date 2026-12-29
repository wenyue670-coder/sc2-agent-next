#Requires -Version 7.4
param(
    [Parameter(Mandatory)][string]$PythonExe,
    [string]$Sc2Path = '',
    [string]$DesktopDir = [Environment]::GetFolderPath('Desktop'),
    [string]$ProgramsDir = [Environment]::GetFolderPath('Programs'),
    [switch]$PlanOnly
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$repo = Split-Path -Parent $PSScriptRoot
if (-not [IO.Path]::IsPathRooted($PythonExe)) { $PythonExe = Join-Path $repo $PythonExe }
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw 'Python executable is not a file' }
if (-not (Test-Path -LiteralPath (Join-Path $repo 'main.py') -PathType Leaf)) { throw 'Project main.py is missing' }
$entry = Join-Path $PSScriptRoot 'open_cockpit.ps1'
if (-not (Test-Path -LiteralPath $entry -PathType Leaf)) { throw 'Cockpit entry is missing' }
# Validate the supplied existing runtime; never bootstrap, download or change policies.
$probe = & $PythonExe -B -c 'import sys, sc2, fastapi, uvicorn; assert sys.version_info >= (3, 12); print("ready")'
if ($LASTEXITCODE -ne 0 -or $probe -notcontains 'ready') { throw 'Selected Python lacks the required driver/API dependencies' }
$pwsh = (Get-Process -Id $PID).Path
# Headless profiles may have known folder paths that have never been created.
# Only the read-only preview may resolve them without checking for existence.
if ($PlanOnly) {
    if (!$DesktopDir) { $DesktopDir = [Environment]::GetFolderPath('Desktop', 'DoNotVerify') }
    if (!$ProgramsDir) { $ProgramsDir = [Environment]::GetFolderPath('Programs', 'DoNotVerify') }
}
if (!$DesktopDir -or !$ProgramsDir) { throw 'Specify -DesktopDir and -ProgramsDir for this Windows profile.' }
$DesktopDir = [IO.Path]::GetFullPath($DesktopDir)
$ProgramsDir = [IO.Path]::GetFullPath($ProgramsDir)
$menu = Join-Path $ProgramsDir 'SC2 指挥舱'
$arguments = '-NoProfile -File "' + $entry + '" -PythonExe "' + $PythonExe + '"'
if ($Sc2Path) {
    $Sc2Path = (Resolve-Path -LiteralPath $Sc2Path).Path
    $arguments += ' -Sc2Path "' + $Sc2Path + '"'
}
$shell = Join-Path $env:SystemRoot 'System32/shell32.dll'
$shortcuts = @(
    @{ path = (Join-Path $DesktopDir 'SC2 指挥舱.lnk'); target = $pwsh; arguments = $arguments; icon = "$shell,16"; description = '打开 SC2 客户端与指挥舱，在规划页选择地图开局' },
    @{ path = (Join-Path $menu '启动指挥舱.lnk'); target = $pwsh; arguments = $arguments; icon = "$shell,16"; description = '打开 SC2 客户端与指挥舱' },
    @{ path = (Join-Path $menu '运行记录.lnk'); target = (Join-Path $env:SystemRoot 'explorer.exe'); arguments = ('"' + (Join-Path $repo 'artifacts') + '"'); icon = "$shell,3"; description = '查看每次运行的 play-日期-时间 记录' },
    @{ path = (Join-Path $menu '使用说明.lnk'); target = (Join-Path $env:SystemRoot 'System32/notepad.exe'); arguments = ('"' + (Join-Path $repo 'docs/LOCAL_PLAY.md') + '"'); icon = "$shell,23"; description = '查看开局、接管、撤退和退出方法' }
)
if ($PlanOnly) {
    @{ starts_client = $false; writes_shortcuts = $false; repository = $repo; python = $PythonExe; shortcuts = $shortcuts } | ConvertTo-Json -Depth 5
    return
}
$wsh = New-Object -ComObject WScript.Shell
# Check every destination before writing any shortcut. Never replace a different app's link.
foreach ($spec in $shortcuts) {
    if (Test-Path -LiteralPath $spec.path) {
        if (-not (Test-Path -LiteralPath $spec.path -PathType Leaf)) { throw ('Shortcut path is not a file: ' + $spec.path) }
        $existing = $wsh.CreateShortcut($spec.path)
        if ($existing.TargetPath -ne $spec.target -or $existing.Arguments -ne $spec.arguments -or $existing.WorkingDirectory -ne $repo) {
            throw ('Existing shortcut has a different owner/configuration; left untouched: ' + $spec.path)
        }
    }
}
foreach ($spec in $shortcuts) {
    $parent = Split-Path -Parent $spec.path
    if (-not (Test-Path -LiteralPath $parent)) { $null = New-Item -ItemType Directory -Path $parent }
    $link = $wsh.CreateShortcut($spec.path)
    $link.TargetPath = $spec.target
    $link.Arguments = $spec.arguments
    $link.WorkingDirectory = $repo
    $link.WindowStyle = 1
    $link.IconLocation = $spec.icon
    $link.Description = $spec.description
    $link.Save()
}
@{ starts_client = $false; installed = $true; shortcuts = $shortcuts } | ConvertTo-Json -Depth 5
