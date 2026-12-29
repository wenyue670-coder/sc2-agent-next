from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.app import create_app


def test_real_pages_version_the_entire_relative_module_graph() -> None:
    client = TestClient(create_app())
    for page in ("/", "/hud", "/setup"):
        response = client.get(page)
        assert response.headers.get("cache-control") == "no-store"
        scripts = re.findall(r'src="(/static/[a-f0-9]{16}/[^" ]+\.js)"', response.text)
        assert scripts, "a new document must not reuse stale unversioned modules"
        asset = client.get(scripts[0])
        assert asset.status_code == 200
        assert asset.headers["cache-control"] == "no-store"
        if page == "/":
            formatter = client.get(urljoin(scripts[0], "./format.js"))
            assert formatter.status_code == 200
            assert "建造工人起点受阻" in formatter.text


def test_restarting_after_a_module_change_invalidates_nested_imports(tmp_path: Path) -> None:
    from api.browser_assets import mount_browser

    for name in ("index.html", "hud.html", "setup.html"):
        (tmp_path / name).write_text('<script type="module" src="/static/app.js"></script>', encoding="utf-8")
    (tmp_path / "app.js").write_text('import "./format.js";', encoding="utf-8")
    (tmp_path / "format.js").write_text('export const label = "old";', encoding="utf-8")
    first = FastAPI()
    mount_browser(first, tmp_path)
    before = TestClient(first).get("/").text
    (tmp_path / "format.js").write_text('export const label = "new";', encoding="utf-8")
    second = FastAPI()
    mount_browser(second, tmp_path)
    client = TestClient(second)
    after = client.get("/").text
    assert before != after
    module = re.search(r'src="([^"]+)"', after)
    assert module is not None
    nested = client.get(urljoin(module.group(1), "./format.js"))
    assert nested.text == 'export const label = "new";'
    assert client.get("/static/app.js").status_code == 200, "keep legacy paths available"
    assert client.get("/static/../../README.md").status_code == 404
