"""T27: the source package version must match the alpha3 tag identity (PEP 440).

This card only aligns source metadata. It does not create/move tags, publish a package,
or claim the repair commit is the original baseline; a future release decides its own
number.
"""

from __future__ import annotations

import pathlib
import tomllib

from packaging.version import Version

ROOT = pathlib.Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
APP = ROOT / "api" / "app.py"


def _project_version() -> str:
    with PYPROJECT.open("rb") as handle:
        return str(tomllib.load(handle)["project"]["version"])


def test_source_version_is_the_pep440_form_of_the_alpha3_tag() -> None:
    raw = _project_version()
    assert raw == "0.2.0a3", f"pyproject version must match tag v0.2.0-alpha3, got {raw!r}"
    parsed = Version(raw)
    assert parsed.base_version == "0.2.0"
    assert parsed.pre is not None, "alpha3 must be a PEP 440 pre-release"
    assert parsed.pre[0] == "a" and parsed.pre[1] == 3
    assert not parsed.is_postrelease and not parsed.is_devrelease


def test_the_old_contradictory_version_is_gone() -> None:
    assert _project_version() != "0.1.0"
    assert 'version = "0.1.0"' not in PYPROJECT.read_text(encoding="utf-8")


def test_runtime_app_version_reads_the_same_metadata() -> None:
    # Approved T27 scope extension: the FastAPI app used to carry a second hard-coded
    # version literal; it must read the unified installed metadata instead.
    from api.app import create_app

    app = create_app()
    assert app.version == _project_version()
    assert app.openapi()["info"]["version"] == _project_version()
    assert 'version="0.1.0"' not in APP.read_text(encoding="utf-8")
