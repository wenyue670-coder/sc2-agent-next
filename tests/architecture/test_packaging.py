"""打包闸：include 必须覆盖全部内部包，前端资源必须声明为 package data。

两条都是"人工核对过、但没人守"的地方，006 审查各抓到一次：

- planning/tactics/view 不在 packages.find.include 里，离开项目目录后 import 直接
  ModuleNotFoundError（当前能跑全靠 run.py 手动 sys.path.insert）。
- browser/static 里的 html/js/css 没有任何 package-data 声明，wheel 里会没有整个前端。

这里只做静态断言；真正的验证是重装一次 editable 包（CI 每次 pip install -e 都会做），
或在 CI 里加一步 pip wheel 后检查 wheel 内容。
"""

from __future__ import annotations

import fnmatch
import pathlib
import tomllib

from tests.architecture.test_imports import INTERNAL_PACKAGES

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
STATIC_DIR = REPO_ROOT / "browser" / "static"


def _setuptools_config() -> dict:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)["tool"]["setuptools"]


def _include_patterns() -> list[str]:
    return list(_setuptools_config()["packages"]["find"]["include"])


def _package_data_patterns(package: str) -> list[str]:
    return list(_setuptools_config().get("package-data", {}).get(package, []))


def test_include_covers_every_internal_package() -> None:
    patterns = _include_patterns()
    missing = [
        package for package in INTERNAL_PACKAGES if not any(fnmatch.fnmatch(package, pattern) for pattern in patterns)
    ]
    assert missing == [], f"pyproject 的 packages.find.include 漏了这些内部包：{missing}"


def test_include_has_no_stale_patterns() -> None:
    stale = [pattern for pattern in _include_patterns() if not any(p.is_dir() for p in REPO_ROOT.glob(pattern))]
    assert stale == [], f"include 里的这些模式匹配不到任何目录：{stale}"


def test_frontend_assets_are_declared_as_package_data() -> None:
    patterns = _package_data_patterns("browser.static")
    assert patterns, "browser/static 没有 package-data 声明：wheel 里会没有整个前端"
    assets = sorted(path.name for path in STATIC_DIR.iterdir() if path.is_file())
    assert assets, "前端静态资源目录是空的"
    uncovered = [name for name in assets if not any(fnmatch.fnmatch(name, pattern) for pattern in patterns)]
    assert uncovered == [], f"这些前端资源不会被装进包里：{uncovered}"
