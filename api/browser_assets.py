"""Serve one coherent cockpit asset version after a local application upgrade."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope


class BrowserAssets(StaticFiles):
    def __init__(self, root: Path) -> None:
        super().__init__(directory=str(root))
        self.root = root
        digest = hashlib.sha256()
        for path in sorted(root.rglob("*")):
            if path.is_file():
                digest.update(path.relative_to(root).as_posix().encode("utf-8"))
                digest.update(path.read_bytes())
        self.asset_version = digest.hexdigest()[:16]

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path.replace("\\", "/").removeprefix(self.asset_version + "/"), scope)
        response.headers["Cache-Control"] = "no-store"
        return response

    def page(self, name: str) -> HTMLResponse:
        source = (self.root / name).read_text(encoding="utf-8")
        source = source.replace('"/static/', '"/static/' + self.asset_version + "/")
        return HTMLResponse(source, headers={"Cache-Control": "no-store"})


def mount_browser(app: FastAPI, root: Path) -> None:
    if not root.exists():
        return
    assets = BrowserAssets(root)
    app.mount("/static", assets, name="static")

    @app.get("/")
    def index() -> HTMLResponse:
        return assets.page("index.html")

    @app.get("/hud")
    def hud() -> HTMLResponse:
        return assets.page("hud.html")

    @app.get("/setup")
    def setup() -> HTMLResponse:
        return assets.page("setup.html")
