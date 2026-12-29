"""指令存档：把"玩家说了什么、系统做了什么、SC2 到底收没收"落盘成可回放的历史。

灵感来自参考项目提案通道的"不可接受，但必须可见"：本层**不改变任何执行语义**——
指令照旧走原路执行，只是在最后留一份 JSONL 快照。真机上"回了好的、什么都没发生"
这类问题最难查，因为中间状态转瞬即逝；这份存档让它们可以被事后回放。

设计约束：
  - 纯函数 to_record 负责"从执行结果里提炼可读字段"，独立可测；
  - append 永远不抛异常——存档失败只能记日志，绝不能反过来影响指令执行。
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def default_archive_path() -> Path:
    """存档位置。用环境变量覆盖，测试与部署都不该写死。"""
    env = os.environ.get("SC2_COMMAND_ARCHIVE")
    if env:
        return Path(env)
    return Path("artifacts") / "commands.jsonl"


def to_record(message: str, result: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """把执行结果提炼成一条可回放的存档记录。

    只保留能回答"这条指令到底怎么了"的字段：原话、动作类型、成败、人话回复、
    运行时结果（含排队数量）、错误、以及策略应用信息。
    """
    runtime = result.get("runtime") or {}
    record: dict[str, Any] = {
        "ts": round(now if now is not None else time.time(), 3),
        "message": message,
        "action": result.get("action"),
        "ok": result.get("ok"),
        "reply": result.get("reply"),
    }
    if runtime:
        record["runtime"] = {
            k: runtime.get(k) for k in ("ok", "message", "queued", "queued_extra", "error") if k in runtime
        }
    if result.get("error"):
        record["error"] = result["error"]
    if result.get("push"):
        record["push"] = {k: result["push"].get(k) for k in ("ok", "units", "message") if k in result["push"]}
    return record


def append_record(path: Path, record: dict[str, Any]) -> bool:
    """追加一条 JSONL。失败返回 False 并记日志，绝不抛异常。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception:
        logger.warning("指令存档写入失败（指令本身不受影响）", exc_info=True)
        return False
