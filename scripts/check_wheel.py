"""Check the exact distribution built by pip wheel, including non-Python runtime files."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent


def verify(path: Path) -> None:
    required = {
        "run.py",
        "main.py",
        "driver/command_policy.json",
        "agent/route_weights.json",
        "agent/verb_evidence.json",
    }
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))
    patterns = config["tool"]["setuptools"]["packages"]["find"]["include"]
    for pattern in patterns:
        folder = pattern.removesuffix("*")
        for file in (ROOT / folder).rglob("*"):
            if file.is_file() and file.suffix in {".py", ".js", ".css", ".html", ".json", ".ps1"}:
                required.add(file.relative_to(ROOT).as_posix())
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        missing = required - names
        unwanted = {
            name
            for name in names
            if Path(name).name.lower() in {"config.json", "credentials.json", ".env", "sample.json"}
            or name.lower().endswith((".sc2map", ".sc2mod", ".sc2replay", ".dds", ".mpq", ".log", ".pyc"))
        }
        if missing or unwanted:
            raise SystemExit(f"Missing files: {sorted(missing)}\nUnexpected files: {sorted(unwanted)}")
        bad = archive.testzip()
        if bad:
            raise SystemExit(f"Bad wheel member: {bad}")
    print(f"{path.name}: verified {len(required)} runtime files")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/check_wheel.py PATH_TO_WHEEL")
    verify(Path(sys.argv[1]))
