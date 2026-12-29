"""Generate docs/STATUS.md from the real gates.

The project used to carry five hand-written "current baseline" numbers (README, AUDIT,
release, plan/006, the checklist).  They drifted apart because every audit had to remember
to update all of them.  This script is the only place those numbers are produced: it runs
the gates, records the git state, and writes one page that the docs link to instead of
copying.

Pure parsing helpers are separated from the subprocess calls so the test suite can pin the
format without running pytest recursively.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATUS_PATH = ROOT / "docs" / "STATUS.md"
KNOWN_LIMITS_PATH = ROOT / "docs" / "STATUS_KNOWN_LIMITS.md"


def parse_pytest_summary(text: str) -> dict[str, int]:
    """Parse the last pytest summary line into counts (missing categories are 0)."""
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for name, pattern in (
        ("passed", r"(\d+) passed"),
        ("failed", r"(\d+) failed"),
        ("skipped", r"(\d+) skipped"),
        ("errors", r"(\d+) errors?"),
    ):
        matches = re.findall(pattern, text)
        if matches:
            counts[name] = int(matches[-1])
    return counts


def parse_mypy_summary(text: str) -> dict[str, int | bool]:
    """Return ``{"ok": bool, "files": n}`` from a mypy run."""
    success = re.search(r"Success: no issues found in (\d+) source files", text)
    if success:
        return {"ok": True, "files": int(success.group(1))}
    errors = re.search(r"Found (\d+) errors? in (\d+) files?", text)
    if errors:
        return {"ok": False, "files": int(errors.group(2))}
    return {"ok": False, "files": 0}


def parse_coverage_summary(text: str) -> int | None:
    """Parse the TOTAL percentage from a pytest-cov term report."""
    matches = re.findall(r"^TOTAL\s+\d+\s+\d+\s+(\d+)%", text, flags=re.MULTILINE)
    return int(matches[-1]) if matches else None


def parse_tool_status(returncode: int, stdout: str) -> dict[str, object]:
    """Normalize one tool's run into a status row."""
    return {"ok": returncode == 0, "output": stdout.strip().splitlines()[-1] if stdout.strip() else ""}


def parse_benchmark_summary(document: Mapping[str, object]) -> dict[str, object]:
    """Summarize an E2 benchmark JSON (meta.games + summary) for one STATUS row."""
    meta = document.get("meta") or {}
    summary = document.get("summary") or {}
    games = meta.get("games") if isinstance(meta, Mapping) else None
    if games is None:
        raw_games = document.get("games")
        games = len(raw_games) if isinstance(raw_games, (list, tuple)) else 0
    winrate = summary.get("winrate") if isinstance(summary, Mapping) else None
    return {
        "games": int(games or 0),
        "winrate": None if winrate is None else float(str(winrate)),
        "crashes": int((summary.get("crashes") if isinstance(summary, Mapping) else 0) or 0),
        "apply_errors_total": int((summary.get("apply_errors_total") if isinstance(summary, Mapping) else 0) or 0),
    }


def render_status(
    *,
    pytest_counts: dict[str, int],
    mypy: Mapping[str, object],
    ruff: dict[str, object],
    ruff_format: dict[str, object],
    git: dict[str, object],
    artifact: dict[str, object] | None,
    known_limits: str,
    timestamp: str,
    coverage: int | None = None,
    benchmark: Mapping[str, object] | None = None,
) -> str:
    """Render the single status page (kept small: numbers + limitations, no prose)."""
    tests = (
        f"{pytest_counts['passed']} passed / {pytest_counts['failed']} failed / "
        f"{pytest_counts['skipped']} skipped / {pytest_counts['errors']} errors"
    )
    lines = [
        "# STATUS",
        "",
        f"> 自动生成，勿手改。`python tools/gen_status.py` 重新生成；生成时间 {timestamp}。",
        "> 文档入口：[README](../README.md) · [ARCHITECTURE](ARCHITECTURE.md) · [已知边界](STATUS_KNOWN_LIMITS.md) · [ADR 索引](adr/README.md)。",
        "> 其他文档只链接本页，不再手写测试数字。",
        "",
        "| 项 | 当前值 |",
        "|---|---|",
        f"| pytest | {tests} |",
        f"| mypy | {'0 error' if mypy.get('ok') else '有错误'}（{mypy.get('files', 0)} files） |",
        f"| ruff check | {'通过' if ruff.get('ok') else '失败'} |",
        f"| ruff format | {'通过' if ruff_format.get('ok') else '失败'} |",
        f"| 覆盖率（6 包门槛 86%） | {f'{coverage}%' if coverage is not None else '未安装 pytest-cov'} |",
        "| CI | 未运行（本地门禁权威，见 README） |",
    ]
    if artifact:
        lines.append(f"| 最近真机证据 | `{artifact.get('name')}` sha256={artifact.get('sha256')} |")
    else:
        lines.append("| 最近真机证据 | 无（artifacts/ 未入库） |")
    if benchmark:
        winrate = benchmark.get("winrate")
        winrate_text = "n/a" if winrate is None else f"{float(str(winrate)):.0%}"
        lines.append(
            "| 最近基准（E2） | "
            f"`{benchmark.get('name')}` games={benchmark.get('games')} winrate={winrate_text} "
            f"crashes={benchmark.get('crashes')} apply_errors={benchmark.get('apply_errors_total')} "
            f"sha256={benchmark.get('sha256')} |"
        )
    else:
        lines.append("| 最近基准（E2） | 无（artifacts/ 未入库） |")
    lines.extend(["", "## 已知边界 / 上轮失败教训", "", known_limits.strip() or "（无记录）", ""])
    return "\n".join(lines)


def _run(command: list[str]) -> tuple[int, str]:
    completed = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return completed.returncode, (completed.stdout or "") + (completed.stderr or "")


def _git_snapshot() -> dict[str, object]:
    head_code, head = _run(["git", "rev-parse", "--short", "HEAD"])
    status_code, status = _run(["git", "status", "--porcelain"])
    return {
        "head": head.strip() if head_code == 0 else "?",
        "dirty": bool(status.strip()) if status_code == 0 else True,
    }


def _latest_artifact() -> dict[str, object] | None:
    artifacts = ROOT / "artifacts"
    if not artifacts.is_dir():
        return None
    # Prefer the P0-0 baseline evidence; benchmark console logs are covered by the E2 row.
    logs = sorted(artifacts.glob("c1-baseline-*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not logs:
        logs = sorted(artifacts.glob("*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not logs:
        return None
    latest = logs[0]
    digest = hashlib.sha256(latest.read_bytes()).hexdigest()[:16]
    return {"name": latest.relative_to(ROOT).as_posix(), "sha256": digest}


def _latest_benchmark() -> dict[str, object] | None:
    """Newest artifacts/e2-baseline-*.json, summarized for the STATUS benchmark row."""
    artifacts = ROOT / "artifacts"
    if not artifacts.is_dir():
        return None
    candidates = sorted(artifacts.glob("e2-baseline-*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not candidates:
        return None
    latest = candidates[0]
    try:
        document = json.loads(latest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    row = parse_benchmark_summary(document)
    row["name"] = latest.relative_to(ROOT).as_posix()
    row["sha256"] = hashlib.sha256(latest.read_bytes()).hexdigest()[:16]
    return row


def _known_limits() -> str:
    if KNOWN_LIMITS_PATH.is_file():
        text = KNOWN_LIMITS_PATH.read_text(encoding="utf-8")
        lines = text.splitlines()
        while lines and lines[0].startswith("#"):
            lines.pop(0)
        return "\n".join(lines).strip()
    return ""


def main() -> int:
    timestamp = datetime.now(UTC).replace(microsecond=0).isoformat()
    coverage_command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--cov=core",
        "--cov=runtime",
        "--cov=flow",
        "--cov=planner",
        "--cov=game",
        "--cov=mechanics",
        "--cov-report=term",
    ]
    coverage_available = importlib.util.find_spec("pytest_cov") is not None
    if coverage_available:
        pytest_code, pytest_out = _run(coverage_command)
        coverage = parse_coverage_summary(pytest_out)
    else:
        pytest_code, pytest_out = _run([sys.executable, "-m", "pytest", "-q"])
        coverage = None
    ruff_code, ruff_out = _run([sys.executable, "-m", "ruff", "check", "."])
    format_code, format_out = _run([sys.executable, "-m", "ruff", "format", "--check", "."])
    mypy_code, mypy_out = _run([sys.executable, "-m", "mypy", ".", "--exclude", "^artifacts/"])
    page = render_status(
        pytest_counts=parse_pytest_summary(pytest_out),
        mypy=parse_mypy_summary(mypy_out),
        ruff=parse_tool_status(ruff_code, ruff_out),
        ruff_format=parse_tool_status(format_code, format_out),
        git=_git_snapshot(),
        artifact=_latest_artifact(),
        known_limits=_known_limits(),
        timestamp=timestamp,
        coverage=coverage,
        benchmark=_latest_benchmark(),
    )
    STATUS_PATH.write_text(page + "\n", encoding="utf-8")
    failures = [
        name
        for name, code in (("pytest", pytest_code), ("ruff", ruff_code), ("format", format_code), ("mypy", mypy_code))
        if code
    ]
    print(f"wrote {STATUS_PATH.relative_to(ROOT)}; failing gates: {failures or 'none'}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
