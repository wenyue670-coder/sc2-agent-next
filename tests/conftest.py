"""共享夹具。

work_dir 替代 pytest 的 tmp_path：在本机受限令牌下，Python 3.13 起 Windows 会把
os.mkdir(mode=0o700) 落成 owner-only ACL，连 pytest 自己建的临时目录都动不了（那两条
永远 error 的测试就是这么来的）。放在仓库里、跑完删掉，CI 上同样可用。
"""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

WORK_ROOT = Path(__file__).resolve().parents[1] / ".pytest-work"


@pytest.fixture()
def work_dir() -> Iterator[Path]:
    path = WORK_ROOT / uuid.uuid4().hex
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)
