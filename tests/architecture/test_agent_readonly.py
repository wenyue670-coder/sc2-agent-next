"""agent 只读锁：agent 包只能读引擎层，不能碰组合层/驱动，不能直接写盘。

参考项目用 agent/readonly.py（23KB）+ 架构测试机械锁死。本项目 agent 目前天然干净
（无 core/driver/api 导入、无文件写入），这道闸把"干净"从现状变成强制：
有人给 agent 加一个 import core.live_pipeline 或一句 open()，当场红。
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT = ROOT / "agent"

# agent 能读的引擎层（按 ADR-0001 分层，6 层组合层以下都是只读）。
ALLOWED_READS = {"game", "mechanics", "tactical_map", "constraint", "planner", "flow", "runtime", "tactics", "planning"}
# 绝对禁止：组合层（core）、传输层（api）、驱动（driver）、浏览器（browser）。
FORBIDDEN = {"core", "api", "driver", "browser"}


def _imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.append((node.lineno, node.names[0].name.split(".")[0]))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.lineno, node.module.split(".")[0]))
    return found


def test_agent_never_imports_composition_or_driver() -> None:
    offenders: list[str] = []
    for path in AGENT.rglob("*.py"):
        for lineno, root in _imports(path):
            if root in FORBIDDEN:
                offenders.append(f"{path.relative_to(ROOT)}:{lineno} imports {root}")
    assert offenders == [], "agent 碰了组合层/传输层/驱动：\n" + "\n".join(offenders)


def test_agent_imports_only_known_engine_layers() -> None:
    """白名单之外的新顶层导入必须显式加进来并说明理由。"""
    stdlib = {
        "os",
        "sys",
        "json",
        "re",
        "time",
        "typing",
        "dataclasses",
        "logging",
        "collections",
        "abc",
        "functools",
        "pathlib",
        "enum",
        "itertools",
        "random",
        "math",
        "uuid",
        "__future__",
    }
    third_party = {"httpx", "pydantic", "openai"}
    unknown: list[str] = []
    for path in AGENT.rglob("*.py"):
        for lineno, root in _imports(path):
            if root in ALLOWED_READS or root in stdlib or root in third_party:
                continue
            unknown.append(f"{path.relative_to(ROOT)}:{lineno} imports {root}")
    assert unknown == [], "agent 导入了白名单之外的顶层包：\n" + "\n".join(unknown)


def test_agent_never_writes_files_directly() -> None:
    """agent 的产出必须走 API 层——自己写盘等于绕过传输层。"""
    offenders: list[str] = []
    for path in AGENT.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for marker in ("open(", "write_text(", "write_bytes("):
            if marker in source:
                offenders.append(f"{path.relative_to(ROOT)} 含 {marker}")
    assert offenders == [], "agent 直接写文件了：\n" + "\n".join(offenders)
