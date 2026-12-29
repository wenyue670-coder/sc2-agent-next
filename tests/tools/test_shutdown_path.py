"""退出路径（006 P1-8）：os._exit() 跳过日志刷新与 atexit，会把游戏子进程留成孤儿。"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_run_py_exits_through_the_normal_path() -> None:
    source = (ROOT / "run.py").read_text(encoding="utf-8")
    assert "os._exit" not in source, "os._exit 跳过 flush/atexit，子进程会变孤儿"
    assert "signal.raise_signal" in source, "优雅退出交给 uvicorn 的信号处理"
