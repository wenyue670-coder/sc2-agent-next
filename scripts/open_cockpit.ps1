#Requires -Version 7.4
param(
    [string]$PythonExe = '',
    [string]$Sc2Path = '',
    [int]$ApiPort = 8000,
    [int]$ClientPort = 50321,
    [string]$OutputDir = '',
    [switch]$NoBrowser,
    [switch]$NoPause,
    [switch]$PlanOnly
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$repo = Split-Path -Parent $PSScriptRoot
$locationPushed = $false
try {
    if (-not $PythonExe) { $PythonExe = Join-Path $repo '.venv/Scripts/python.exe' }
    if (-not [IO.Path]::IsPathRooted($PythonExe)) { $PythonExe = Join-Path $repo $PythonExe }
    $PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw 'Python executable is not a file' }
    $options = @{ PythonExe = $PythonExe; ApiPort = $ApiPort; ClientPort = $ClientPort }
    if ($Sc2Path) { $options.Sc2Path = $Sc2Path }
    if ($OutputDir) { $options.OutputDir = $OutputDir }
    if ($NoBrowser) { $options.NoBrowser = $true }
    Push-Location -LiteralPath $repo
    $locationPushed = $true
    if ($PlanOnly) {
        & (Join-Path $PSScriptRoot 'play_external.ps1') @options -PlanOnly
        return
    }
    $Host.UI.RawUI.WindowTitle = 'SC2 指挥舱'
    Write-Host 'SC2 指挥舱 — 正在启动客户端与驾驶舱'
    Write-Host "页面：http://127.0.0.1:$ApiPort/"
    Write-Host '请勿重复启动。进入驾驶舱后，在“规划”中选择地图并开局。'
    Write-Host '退出时请使用驾驶舱右上角“⏻ 退出”；启动窗口会自动收尾。'
    Write-Host ("运行记录：" + (Join-Path $repo 'artifacts'))
    & (Join-Path $PSScriptRoot 'play_external.ps1') @options
} catch {
    [Console]::Error.WriteLine('未能启动指挥舱：' + $_.Exception.Message)
    [Console]::Error.WriteLine('如果已有游戏或驾驶舱，请先回到原窗口；本入口不会关闭其他进程。')
    [Console]::Error.WriteLine('请保留以上错误，查看开始菜单“SC2 指挥舱 → 使用说明/运行记录”。')
    if (-not $NoPause) { $null = Read-Host '按回车关闭此提示' }
    exit 1
} finally {
    if ($locationPushed) { Pop-Location }
}
