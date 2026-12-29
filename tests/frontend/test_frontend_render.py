"""前端转义闸（006 P0-5）：渲染函数的输出里不能出现未转义的标记。

断言写在 node 里（render.test.mjs），用最小 DOM stub 调真实渲染函数——测行为，而不是
"每个插值都调了 escapeHtml"这种写法断言。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).with_name("render.test.mjs")


def test_rendered_payloads_are_escaped() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node unavailable; the escaping assertions need it")
        return
    proc = subprocess.run(
        [node, str(RUNNER)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, f"escaping assertions failed:\n{proc.stdout}\n{proc.stderr}"
    assert "render assertions passed" in proc.stdout
