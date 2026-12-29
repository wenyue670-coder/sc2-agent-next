# Authoritative local gate (no cloud CI, Q3-A): full clean venv in a throwaway directory.
#
# T26: this gate is authoritative for the locked combination
#   Windows CPython 3.12 + requirements/constraints-win-py312.txt (dev/api/driver extras).
# T26A: entry protection.  Mutation only ever targets a validated managed directory
#   (artifacts/verify-env or artifacts/verify-env-<suffix>); interpreter/constraint probe
#   failures stop before creating, deleting or installing anything.
#
# Usage:
#   $env:PYTHON312 = "C:\path\to\python.exe"   # 3.12 interpreter (recommended)
#   powershell -ExecutionPolicy Bypass -File scripts/verify_clean_env.ps1
#   ... -PythonExe <path> -VenvDir artifacts/verify-env-<suffix> -BudgetBase <git-ref>
#
# -BudgetBase is optional and must be an explicit git ref: with it the readonly budget
# ratchet compares today's BUDGETS against that baseline.  A source ZIP without .git
# reports "Git budget ratchet NOT executed" instead of pretending it passed.

param(
    [string]$PythonExe = "",
    [string]$VenvDir = "artifacts/verify-env",
    [string]$BudgetBase = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Artifacts = Join-Path $Root "artifacts"
$Constraints = Join-Path $Root "requirements/constraints-win-py312.txt"

function Resolve-Python {
    param([string]$Requested)
    if ($Requested) { return $Requested }
    if ($env:PYTHON312) { return $env:PYTHON312 }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        try {
            $resolved = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $resolved) { return $resolved.Trim() }
        } catch {
            # fall through to python on PATH
        }
    }
    return "python"
}

function Resolve-ManagedVenv {
    param([string]$Requested)

    $candidate = if ([System.IO.Path]::IsPathRooted($Requested)) { $Requested } else { Join-Path $Root $Requested }
    try {
        $resolved = [System.IO.Path]::GetFullPath($candidate)
    } catch {
        throw "refusing -VenvDir '$Requested': cannot normalize the path"
    }
    $sep = [char[]]@([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
    $rootFull = [System.IO.Path]::GetFullPath($Root).TrimEnd($sep)
    $artifactsFull = [System.IO.Path]::GetFullPath($Artifacts).TrimEnd($sep)
    $comparison = [System.StringComparison]::OrdinalIgnoreCase

    if ($resolved.TrimEnd($sep).Equals($rootFull, $comparison)) {
        throw "refusing -VenvDir '$Requested': resolves to the project root"
    }
    if ($resolved.TrimEnd($sep).Equals($artifactsFull, $comparison)) {
        throw "refusing -VenvDir '$Requested': resolves to the artifacts root"
    }
    $parent = [System.IO.Path]::GetDirectoryName($resolved)
    $parentFull = if ($parent) { [System.IO.Path]::GetFullPath($parent).TrimEnd($sep) } else { "" }
    if (-not $parentFull.Equals($artifactsFull, $comparison)) {
        throw "refusing -VenvDir '$Requested': managed envs must be direct children of artifacts/"
    }
    $leaf = [System.IO.Path]::GetFileName($resolved)
    if ($leaf -notmatch '^verify-env(-[A-Za-z0-9_-]+)?$') {
        throw "refusing -VenvDir '$Requested': name must be verify-env or verify-env-<suffix>"
    }
    foreach ($probe in @($rootFull, $artifactsFull)) {
        if (Test-Path -LiteralPath $probe) {
            $item = Get-Item -LiteralPath $probe -Force
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                throw "refusing -VenvDir '$Requested': '${probe}' is a reparse point"
            }
        }
    }
    $exists = $false
    if (Test-Path -LiteralPath $resolved) {
        $item = Get-Item -LiteralPath $resolved -Force
        if (-not $item.PSIsContainer) {
            throw "refusing -VenvDir '$Requested': existing target is not a directory"
        }
        if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw "refusing -VenvDir '$Requested': existing target is a reparse point"
        }
        if (-not (Test-Path -LiteralPath (Join-Path $resolved "pyvenv.cfg") -PathType Leaf)) {
            throw "refusing -VenvDir '$Requested': existing directory has no pyvenv.cfg"
        }
        $exists = $true
    }
    return [pscustomobject]@{ Path = $resolved; Exists = $exists }
}

function Invoke-Check {
    param(
        [string]$Name,
        [scriptblock]$Command
    )
    Write-Host "Running $Name..."
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE"
    }
}

$PythonExe = Resolve-Python $PythonExe
Push-Location $Root
try {
    $infoJson = & $PythonExe -c "import json, platform, sys; print(json.dumps({'version': list(sys.version_info[:3]), 'platform': sys.platform, 'implementation': sys.implementation.name, 'executable': sys.executable}))"
    $probeExit = $LASTEXITCODE
    if ($probeExit -ne 0) {
        throw "interpreter metadata probe failed with exit code $probeExit"
    }
    if (-not $infoJson) {
        throw "interpreter metadata probe produced no JSON"
    }
    try {
        $info = $infoJson | ConvertFrom-Json
    } catch {
        throw "interpreter metadata JSON parse failed: $($_.Exception.Message)"
    }
    if ($null -eq $info -or $null -eq $info.version -or $null -eq $info.platform -or $null -eq $info.implementation) {
        throw "interpreter metadata is incomplete"
    }
    $isWin312 = $info.platform -eq "win32" -and $info.version[0] -eq 3 -and $info.version[1] -eq 12 -and $info.implementation -eq "cpython"

    Write-Host "Python: $PythonExe"
    Write-Host "Version: $($info.version -join '.') ($($info.implementation), $($info.platform))"

    $managed = Resolve-ManagedVenv $VenvDir

    if ($isWin312) {
        if (-not (Test-Path -LiteralPath $Constraints -PathType Leaf)) {
            throw "locked Windows CPython 3.12 requires the constraints file: $Constraints"
        }
        try {
            $constraintText = Get-Content -LiteralPath $Constraints -Raw -ErrorAction Stop
        } catch {
            throw "constraints file is not readable: $($_.Exception.Message)"
        }
        if ([string]::IsNullOrWhiteSpace($constraintText)) {
            throw "constraints file is empty: $Constraints"
        }
        $constrained = $true
        Write-Host "Target: Windows CPython 3.12 -> applying requirements/constraints-win-py312.txt"
    } else {
        $constrained = $false
        Write-Host "WARNING: not Windows CPython 3.12; constraints are NOT applied."
        Write-Host "WARNING: this run does not verify the locked platform and must not be reported as such."
    }

    if (-not (Test-Path -LiteralPath $Artifacts)) {
        New-Item -ItemType Directory -Path $Artifacts | Out-Null
    }
    if ($managed.Exists) {
        Write-Host "Removing managed env: $($managed.Path)"
        Remove-Item -LiteralPath $managed.Path -Recurse -Force
    }

    Write-Host "Creating clean venv: $($managed.Path)"
    & $PythonExe -m venv $managed.Path
    if ($LASTEXITCODE -ne 0) {
        throw "venv creation failed with exit code $LASTEXITCODE"
    }
    $Python = Join-Path $managed.Path "Scripts\python.exe"
    $env:PIP_NO_CACHE_DIR = "1"
    $env:PIP_DISABLE_PIP_VERSION_CHECK = "1"

    $toolArgs = @("install", "--no-cache-dir")
    if ($constrained) { $toolArgs += @("-c", $Constraints) }
    $toolArgs += @("pip", "setuptools>=68", "wheel")
    Invoke-Check "pip install build tooling" { & $Python -m pip @toolArgs }

    Write-Host "Installing project with dev/api/driver extras..."
    $installArgs = @("install", "--no-cache-dir", "--no-build-isolation")
    if ($constrained) { $installArgs += @("-c", $Constraints) }
    $installArgs += @("-e", ".[dev,api,driver]")
    Invoke-Check "pip install" { & $Python -m pip @installArgs }

    Invoke-Check "pip check" { & $Python -m pip check }
    # artifacts/ holds the throwaway venv and runtime products; it is not source.
    Invoke-Check "ruff check" { & $Python -m ruff check . --exclude artifacts }
    Invoke-Check "ruff format check" { & $Python -m ruff format --check . --exclude artifacts }
    Invoke-Check "mypy" { & $Python -m mypy core game mechanics flow planner runtime tactics planning driver agent api view }
    Invoke-Check "pytest" { & $Python -m pytest -q }
    Invoke-Check "coverage" { & $Python -m pytest -q --cov=core --cov=runtime --cov=flow --cov=planner --cov=game --cov=mechanics --cov-report=term --cov-fail-under=86 }
    Invoke-Check "offline benchmark" { & $Python tools/benchmark.py --offline --frames 11 --out artifacts/bench-offline.json }
    Invoke-Check "adr index" { & $Python tools/gen_adr_index.py --check }

    if ($BudgetBase) {
        if (Test-Path -LiteralPath (Join-Path $Root ".git")) {
            Invoke-Check "budget ratchet (base $BudgetBase)" { & $Python tools/check_budget_ratchet.py --base $BudgetBase }
        } else {
            Write-Host "WARNING: no .git in this source package; Git budget ratchet NOT executed."
            Write-Host "WARNING: do not report the Git budget ratchet as passed for this run; the static budget tests above still ran."
        }
    } else {
        Write-Host "Budget ratchet: not requested; pass -BudgetBase <ref> to compare budgets against a Git baseline."
    }

    if ($constrained) {
        Write-Host "CLEAN ENV OK (win-py312 constraints applied)"
    } else {
        Write-Host "CLEAN ENV OK (UNVERIFIED platform: constraints not applied)"
    }
} finally {
    Pop-Location
}