# Creates a clean, organized distributable zip for sc2_agent_next.
#
# Layout:
#   sc2_agent_next/
#   ├── 使用说明.txt          <- configure the existing environment and desktop entry
#   ├── 程序源码/              <- runnable project (import-safe English paths inside)
#   └── 文档/                  <- user docs copied from docs/release

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Dist = Join-Path $Root "dist"
$Staging = Join-Path $Dist "staging"
$PackageRoot = Join-Path $Staging "sc2_agent_next"
$Zip = Join-Path $Dist "sc2_agent_next.zip"

if (Test-Path $Dist) {
    Remove-Item -Recurse -Force $Dist
}
New-Item -ItemType Directory -Force $PackageRoot | Out-Null

# No batch wrapper: desktop shortcuts target the visible, source-controlled entry.

# 2. Quick usage guide.
$GuidePath = Join-Path $PackageRoot "使用说明.txt"
$GuideLines = @(
    'SC2 Agent Next 使用说明',
    '======================',
    '',
    '1. 先按 程序源码/README.md 准备已有 Python 环境与 SC2',
    '2. 在 PowerShell 7.4+ 中运行 程序源码/scripts/install_shortcuts.ps1 -PythonExe <环境里的python.exe>',
    '3. 双击生成的桌面 SC2 指挥舱；安装器不会联网安装或改变安全设置',
    '4. 启动后打开 http://127.0.0.1:8000',
    '   - /setup  首次设置向导',
    '   - /       驾驶舱',
    '   - /hud    玩家 HUD',
    '5. 也可以运行 程序源码/main.py 查看更多命令',
    '',
    '更多文档见文档文件夹。'
)
$Guide = $GuideLines -join "`r`n"
[System.IO.File]::WriteAllText($GuidePath, $Guide, [System.Text.Encoding]::UTF8)

# 3. Copy runnable source, excluding local environment/caches.
$SourceDest = Join-Path $PackageRoot "程序源码"
New-Item -ItemType Directory -Force $SourceDest | Out-Null

$ExcludeNames = @(
    "start.bat",
    ".venv",
    ".venv-check",
    ".git",
    ".github",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "__pycache__",
    "logs",
    "artifacts",
    "dist",
    "config.json",
    ".sc2path",
    "sc2_agent_next.egg-info",
    # Development gates stay in the repository (ADR-0030) and are excluded HERE, at the
    # packaging boundary, instead of being deleted from version control.
    "tests"
)

$items = Get-ChildItem -Force $Root | Where-Object { $ExcludeNames -notcontains $_.Name }
foreach ($item in $items) {
    Copy-Item -Path $item.FullName -Destination (Join-Path $SourceDest $item.Name) -Recurse -Force
}

# 3b. Prune excluded entries a top-level filter cannot see: Copy-Item -Recurse brings
# nested __pycache__ / caches along, so filtering only the top level shipped them.
$pruned = Get-ChildItem -Recurse -Force $SourceDest |
    Where-Object { $ExcludeNames -contains $_.Name } |
    Sort-Object { $_.FullName.Length } -Descending
foreach ($entry in $pruned) {
    if (Test-Path $entry.FullName) {
        Remove-Item -Recurse -Force $entry.FullName
    }
}

# 3c. Verify the staged tree really is clean before zipping.
$Forbidden = @("tests", ".git", ".github", "__pycache__", ".mypy_cache", ".ruff_cache", "logs", "config.json", ".venv")
$leaks = Get-ChildItem -Recurse -Force $Staging | Where-Object { $Forbidden -contains $_.Name }
if ($leaks) {
    $names = ($leaks | ForEach-Object { $_.FullName.Substring($Staging.Length + 1) }) -join ", "
    throw "package staging contains excluded entries: $names"
}

# 4. Copy release docs to a top-level Chinese-named folder.
$DocsDest = Join-Path $PackageRoot "文档"
New-Item -ItemType Directory -Force $DocsDest | Out-Null
$ReleaseDocs = Join-Path $Root "docs\release"
if (Test-Path $ReleaseDocs) {
    Copy-Item -Path (Join-Path $ReleaseDocs "*") -Destination $DocsDest -Recurse -Force
}
Copy-Item -Path (Join-Path $Root "README.md") -Destination (Join-Path $DocsDest "README.md") -Force

# 5. Zip.
Compress-Archive -Path (Join-Path $Staging "*") -DestinationPath $Zip -CompressionLevel Optimal
Remove-Item -Recurse -Force $Staging

# 6. Verify the produced archive: the same forbidden entries must not appear inside it.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [System.IO.Compression.ZipFile]::OpenRead($Zip)
try {
    $bad = @()
    foreach ($entry in $archive.Entries) {
        $parts = $entry.FullName -split "/"
        foreach ($part in $parts) {
            if ($Forbidden -contains $part) { $bad += $entry.FullName; break }
        }
    }
} finally {
    $archive.Dispose()
}
if ($bad) {
    $head = ($bad | Select-Object -First 5) -join ", "
    throw "zip contains excluded entries ($($bad.Count)): $head"
}

$sizeMB = [math]::Round((Get-Item $Zip).Length / 1MB, 2)
Write-Host "Created $Zip ($sizeMB MB); verified no excluded entries"
