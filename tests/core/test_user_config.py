"""用户配置的落盘方式（006 P0-1）：密钥不进 config.json，写入原子且尽量收紧权限。

夹具不用 pytest 的 tmp_path：本机受限令牌下 pytest 自建临时目录会失败（那两个已知的
environment error），所以改用仓库内的临时目录，跑完删掉。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from core import user_config
from core.user_config import UserConfig

TMP_ROOT = Path(__file__).resolve().parents[2] / ".pytest-user-config"
SECRET = "sk-test-abcdefghijklmnopqrstuvwxyz"


@pytest.fixture()
def isolated(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path]]:
    root = TMP_ROOT / uuid.uuid4().hex
    root.mkdir(parents=True)
    config_path = root / "config.json"
    credentials_path = root / "credentials.json"
    monkeypatch.setattr(user_config, "CONFIG_PATH", config_path)
    monkeypatch.setattr(user_config, "CREDENTIALS_PATH", credentials_path)
    try:
        yield config_path, credentials_path
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_api_key_never_lands_in_config_json(isolated: tuple[Path, Path]) -> None:
    config_path, credentials_path = isolated
    user_config.save_config(UserConfig(race="protoss", api_key=SECRET))

    text = config_path.read_text(encoding="utf-8")
    assert SECRET not in text
    assert "api_key" not in text, "config.json 里不该再有 api_key 字段"
    assert json.loads(text)["race"] == "protoss"

    assert json.loads(credentials_path.read_text(encoding="utf-8"))["api_key"] == SECRET
    assert user_config.load_config().api_key == SECRET


def test_credentials_file_wins_over_a_legacy_key_in_config_json(isolated: tuple[Path, Path]) -> None:
    config_path, credentials_path = isolated
    config_path.write_text(json.dumps({"api_key": "sk-legacy-value"}), encoding="utf-8")
    credentials_path.write_text(json.dumps({"api_key": SECRET}), encoding="utf-8")
    assert user_config.load_config().api_key == SECRET


def test_empty_api_key_keeps_the_stored_one(isolated: tuple[Path, Path]) -> None:
    _, credentials_path = isolated
    user_config.save_config(UserConfig(api_key=SECRET))
    user_config.save_config(UserConfig(api_key=""))
    assert json.loads(credentials_path.read_text(encoding="utf-8"))["api_key"] == SECRET


def test_config_write_is_atomic(isolated: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    config_path, _ = isolated
    replaced: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def spy(src: str, dst: str) -> None:
        replaced.append((Path(src), Path(dst)))
        assert Path(src).parent == Path(dst).parent, "临时文件必须和目标同目录"
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    user_config.save_config(UserConfig(race="zerg"))
    assert replaced and replaced[-1][1] == config_path
    assert list(config_path.parent.glob(".*.tmp")) == [], "原子写不能留下临时文件"


def test_save_api_key_tightens_permissions(isolated: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    _, credentials_path = isolated
    seen: list[Path] = []
    monkeypatch.setattr(user_config, "_tighten_permissions", seen.append)
    user_config.save_api_key(SECRET)
    assert seen == [credentials_path]


def test_corrupt_credentials_file_is_ignored_not_fatal(isolated: tuple[Path, Path]) -> None:
    _, credentials_path = isolated
    credentials_path.write_text("{not json", encoding="utf-8")
    assert user_config.load_api_key() == ""


@pytest.mark.skipif(os.name != "nt", reason="Windows ACL check")
def test_credentials_file_is_not_world_readable(isolated: tuple[Path, Path]) -> None:
    """收紧权限可能因受限令牌失败，但结果至少不能是 Everyone / BUILTIN\\Users 可读。"""
    _, credentials_path = isolated
    user_config.save_config(UserConfig(api_key=SECRET))
    user_config._tighten_permissions(credentials_path)  # 尽力而为，不能抛
    acl_file = credentials_path.with_suffix(".acl.txt")
    with acl_file.open("w", encoding="utf-8") as handle:
        subprocess.run(["icacls", str(credentials_path)], stdout=handle, stderr=subprocess.DEVNULL, check=False)
    acl = acl_file.read_text(encoding="utf-8", errors="replace")
    assert "Everyone" not in acl
    assert "BUILTIN\\Users" not in acl
