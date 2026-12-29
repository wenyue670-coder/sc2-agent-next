"""Q4 documentation gates: generated ADR index, stale numbers, and path references.

The project had three duplicated architecture diagrams and 26 backtick path references that
could silently point at deleted files.  These checks make the docs part of the gate instead
of trusting review: the ADR index must match its front-matter, current docs must not quote
old test baselines, and repo-path backticks must exist (tombstones count as existing).
"""

from __future__ import annotations

import pathlib
import re
from pathlib import Path

import pytest

from tools.gen_adr_index import ADR_DIR, load_entries, parse_front_matter, render_index
from tools.gen_adr_index import check as adr_index_is_current

ROOT = pathlib.Path(__file__).resolve().parents[2]

# \s instead of literal spaces: the acceptance grep for old baselines must only hit history.
STALE_NUMBERS = re.compile(r"790\s+passed|246\s+源文件|549\s+passed|GitHub\s+Actions")
PATH_TOKEN = re.compile(r"`([^`\n]+)`")
DOC_FILES = [
    ROOT / "README.md",
    ROOT / "CHANGELOG.md",
    ROOT / "CONTRIBUTING.md",
    ROOT / "SCOPE.md",
    ROOT / "DECISIONS.md",
    ROOT / "docs" / "ARCHITECTURE.md",
    ROOT / "docs" / "STATUS.md",
    ROOT / "docs" / "STATUS_KNOWN_LIMITS.md",
    ROOT / "docs" / "adr" / "README.md",
    ROOT / "docs" / "plan" / "README.md",
    ROOT / "docs" / "release" / "README.md",
    ROOT / "docs" / "spec" / "README.md",
    *sorted((ROOT / "docs").glob("*.md")),
]
# Non-repo paths that legitimately appear in backticks (user config, runtime output, ...).
PATH_WHITELIST = {
    "config.json",
    "credentials.json",
    ".sc2path",
    "SC2PATH",
    "Maps/",
    "Mods/",
    "Mods/core.SC2Mod",
    ".venv",
    "LICENSE",
    "docs/spec/002-004",
    "spec-002/003",
    "spec-003/006",
    "spec-003/004",
    "spec-002/005",
    "artifacts/",
    "artifacts/bench-offline.json",
    "artifacts/bench-baseline.json",
    "tests/fixtures/real_snapshots/",
}


def _is_current_doc(path: pathlib.Path) -> bool:
    return "docs\\history" not in str(path) and "/history/" not in str(path)


def test_readme_is_short_and_links_the_status_and_architecture_pages() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert len(readme.splitlines()) <= 200, "README must stay a one-page entry point"
    assert "docs/STATUS.md" in readme
    assert "docs/ARCHITECTURE.md" in readme
    status = (ROOT / "docs" / "STATUS.md").read_text(encoding="utf-8")
    architecture = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "ARCHITECTURE.md" in status or "README.md" in status
    assert "STATUS.md" in architecture


def test_adr_index_is_generated_from_front_matter() -> None:
    entries = load_entries(ADR_DIR)
    assert len(entries) == 38
    assert adr_index_is_current()
    index = (ADR_DIR / "README.md").read_text(encoding="utf-8")
    assert "| 0001 |" in index and "| 0038 |" in index
    for entry in entries:
        assert entry["date"], f"{entry['number']} has no date"
        assert "未标注" not in entry["status"], f"{entry['number']} has no status"
    bad = [entry["number"] for entry in entries if "| 0001 |" not in render_index(entries)]
    assert bad == []


def test_every_adr_has_front_matter() -> None:
    for path in sorted(ADR_DIR.glob("0*.md")):
        fields, _body = parse_front_matter(path.read_text(encoding="utf-8"))
        assert fields.get("status"), f"{path.name} has no front-matter status"
        assert fields.get("date"), f"{path.name} has no front-matter date"


def test_current_docs_do_not_quote_stale_gate_numbers() -> None:
    offenders: list[str] = []
    for path in sorted(ROOT.rglob("*.md")):
        if ".venv" in path.parts or not _is_current_doc(path):
            continue
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if STALE_NUMBERS.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{line_number}: {line.strip()}")
    assert offenders == [], "old baselines/CI claims must live in docs/history only:\n" + "\n".join(offenders)


KNOWN_TOP_DIRS = {
    "core",
    "game",
    "mechanics",
    "tactical_map",
    "constraint",
    "planner",
    "flow",
    "runtime",
    "tactics",
    "planning",
    "driver",
    "agent",
    "api",
    "browser",
    "view",
    "tools",
    "tests",
    "docs",
    "scripts",
    ".github",
    "artifacts",
    "release",
}
PATH_EXTENSIONS = (".py", ".md", ".json", ".toml", ".ps1", ".sh", ".js", ".mjs", ".yml", ".yaml", ".txt")

# Runtime products are not delivered with the source tree: a canonical relative artifacts/...
# reference or a bare filename from a known artifact family may legitimately be absent from a
# clean checkout. Nothing else is exempt. These three references are the ones a clean source
# package (without the local artifacts/ directory) cannot resolve.
RUNTIME_ARTIFACT_DIR = "artifacts"
RUNTIME_ARTIFACT_NAME_PATTERNS = (
    re.compile(r"e2-baseline-\d{8}\.json"),
    re.compile(r"c1-baseline-\d{8}-\d{6}-summary\.log"),
)
ORIGINAL_RUNTIME_ARTIFACT_REFERENCES = (
    "c1-baseline-20261019-012248-summary.log",
    "e2-baseline-20261019.json",
    "artifacts/e2-baseline-20261019.json",
)
ORDINARY_MISSING_REPO_PATHS = ("core/missing.py", "docs/missing.md", "normal.json")


def _is_runtime_artifact_reference(token: str) -> bool:
    """Only canonical relative artifacts/... refs and known bare artifact names may be absent.

    Runtime products (E2 benchmark JSON, real-machine summary logs) are gitignored and not
    delivered with the source; a canonical ``artifacts/...`` reference may therefore point at
    a file that only exists on the machine that produced it. A bare filename is exempt only
    when it belongs to a known artifact family. Anything else — ``..``, absolute paths, drive
    letters, other directories — is still a repo path and must exist.
    """
    cleaned = token.strip().rstrip(".,:;")
    if not cleaned or "\\" in cleaned or cleaned.startswith("/") or re.match(r"[A-Za-z]:", cleaned):
        return False
    parts = cleaned.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if parts[0] == RUNTIME_ARTIFACT_DIR:
        return len(parts) > 1
    if len(parts) != 1:
        return False
    return any(pattern.fullmatch(cleaned) for pattern in RUNTIME_ARTIFACT_NAME_PATTERNS)


def _looks_like_repo_path(token: str) -> bool:
    if not token or " " in token or any(char in token for char in "*?<>{}|$()[]=~\\::"):
        return False
    if token.startswith(("-", "~", "/", "http", "www", "python", "pip", "npm", "node ")):
        return False
    token = token.strip().rstrip(".,:;")
    if token in PATH_WHITELIST or token.endswith("/"):
        return False
    if token.endswith(PATH_EXTENSIONS):
        return "/" in token or Path(token).name == token  # bare filename: resolve beside source
    # Directory references must start with a known top-level directory to count.
    return "/" in token and token.split("/", 1)[0] in KNOWN_TOP_DIRS


def _path_exists(token: str, source: pathlib.Path) -> bool:
    cleaned = token.strip().rstrip(".,:;")
    candidates = [ROOT / cleaned, source.parent / cleaned]
    return any(candidate.exists() for candidate in candidates)


def _missing_backticked_paths(doc_files: list[pathlib.Path]) -> list[str]:
    missing: list[str] = []
    for path in doc_files:
        if not path.is_file() or not _is_current_doc(path):
            continue
        text = path.read_text(encoding="utf-8")
        for token in PATH_TOKEN.findall(text):
            if _is_runtime_artifact_reference(token):
                continue
            if not _looks_like_repo_path(token):
                continue
            if not _path_exists(token, path):
                missing.append(f"{path.relative_to(ROOT)}: `{token}`")
    return missing


def test_backticked_repo_paths_exist() -> None:
    missing = _missing_backticked_paths(DOC_FILES)
    assert missing == [], "backticked repo paths that do not exist:\n" + "\n".join(missing)


@pytest.mark.parametrize("token", ORIGINAL_RUNTIME_ARTIFACT_REFERENCES)
def test_runtime_artifact_references_are_recognised(token: str) -> None:
    assert _is_runtime_artifact_reference(token)


@pytest.mark.parametrize("token", ORDINARY_MISSING_REPO_PATHS)
def test_ordinary_repo_paths_are_not_runtime_artifacts(token: str) -> None:
    assert not _is_runtime_artifact_reference(token)
    assert _looks_like_repo_path(token)
    assert not _path_exists(token, ROOT / "docs" / "STATUS.md")


@pytest.mark.parametrize(
    "token",
    [
        "artifacts/../core/missing.py",
        "artifacts/../../etc/passwd",
        "/artifacts/e2-baseline-20261019.json",
        "C:/artifacts/e2-baseline-20261019.json",
        "docs/e2-baseline-20261019.json",
        "my-baseline.json",
        "e2-baseline-2026109.json",
    ],
)
def test_non_canonical_paths_get_no_artifact_exemption(token: str) -> None:
    assert not _is_runtime_artifact_reference(token)


def test_doc_gate_still_flags_ordinary_missing_paths(work_dir: pathlib.Path) -> None:
    doc = work_dir / "synthetic.md"
    doc.write_text(" ".join(f"`{token}`" for token in ORDINARY_MISSING_REPO_PATHS) + "\n", encoding="utf-8")
    missing = _missing_backticked_paths([doc])
    assert len(missing) == len(ORDINARY_MISSING_REPO_PATHS)
    for token in ORDINARY_MISSING_REPO_PATHS:
        assert any(f"`{token}`" in entry for entry in missing), token


def test_doc_gate_accepts_runtime_artifact_references(work_dir: pathlib.Path) -> None:
    doc = work_dir / "synthetic.md"
    doc.write_text(" ".join(f"`{token}`" for token in ORIGINAL_RUNTIME_ARTIFACT_REFERENCES) + "\n", encoding="utf-8")
    assert _missing_backticked_paths([doc]) == []
