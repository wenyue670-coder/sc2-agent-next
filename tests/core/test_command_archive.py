"""指令存档的单元测试：提炼逻辑 + 写盘行为。

写盘测试不用 pytest 的 tmp_path：受限令牌下 tmp_path 的清理阶段会报 PermissionError
（3.13+ 的 owner-only ACL 行为，详见 pyproject 注释），改用工作区内的固定临时目录。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from core.command_archive import append_record, default_archive_path, to_record

_SCRATCH = Path(__file__).resolve().parents[2] / ".archive-test-tmp"


@pytest.fixture(autouse=True)
def _scratch():
    shutil.rmtree(_SCRATCH, ignore_errors=True)
    _SCRATCH.mkdir(parents=True, exist_ok=True)
    yield
    shutil.rmtree(_SCRATCH, ignore_errors=True)


def test_record_keeps_the_question_and_the_verdict() -> None:
    record = to_record(
        "造三个机枪兵",
        {
            "action": "runtime_op",
            "ok": True,
            "reply": "好的，训练2个机枪兵，另外1个已排队",
            "runtime": {"ok": True, "queued_extra": 1, "message": "好的，训练2个机枪兵，另外1个已排队"},
        },
        now=1000.0,
    )
    assert record["message"] == "造三个机枪兵"
    assert record["ok"] is True
    assert record["runtime"]["queued_extra"] == 1
    assert record["ts"] == 1000.0


def test_record_carries_failures_too() -> None:
    """失败也必须可见——这正是档案层的存在意义。"""
    record = to_record("造星港", {"action": "runtime_op", "ok": False, "error": "没做成：目录里没有这个建筑"})
    assert record["ok"] is False
    assert record["error"] == "没做成：目录里没有这个建筑"


def test_record_drops_internal_runtime_noise() -> None:
    """存档只留可读字段：unit_refs 这类内部细节不进档案。"""
    record = to_record("前压", {"action": "runtime_op", "ok": True, "runtime": {"ok": True, "unit_refs": ["u1"]}})
    assert "unit_refs" not in record.get("runtime", {})


def test_append_writes_jsonl_lines() -> None:
    path = _SCRATCH / "commands.jsonl"
    assert append_record(path, to_record("开矿", {"action": "runtime_op", "ok": True}, now=1.0)) is True
    assert append_record(path, to_record("撤退", {"action": "runtime_op", "ok": False}, now=2.0)) is True
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [line["message"] for line in lines] == ["开矿", "撤退"]


def test_append_failure_never_raises() -> None:
    """存档失败只能返回 False，绝不能把指令执行拖下水。"""
    blocker = _SCRATCH / "blocker"
    blocker.write_text("i am a file", encoding="utf-8")
    bad = blocker / "commands.jsonl"  # 父路径是文件，mkdir 会失败
    assert append_record(bad, to_record("x", {"action": "chat"})) is False


def test_archive_path_comes_from_env(monkeypatch) -> None:
    target = _SCRATCH / "custom.jsonl"
    monkeypatch.setenv("SC2_COMMAND_ARCHIVE", str(target))
    assert default_archive_path() == target
