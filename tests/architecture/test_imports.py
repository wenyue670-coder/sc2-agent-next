"""M0 dependency red-line tests (ADR-0001 acceptance 1; G1/G2).

The check is AST-based over source files, so an illegal import added anywhere in the
checked package set makes the corresponding test fail — no runtime import needed and
no ability to hide behind lazy imports.

Layers (lower number = lower level):
    game(0) < mechanics/tactical_map(1) < constraint(2) < planner(3)
    < flow(4) < runtime(5) < agent/api/browser(6)
    driver is special: it may only import game internally.

Enforced from ADR-0001 / ADR-0025 / acceptance G2:
    - no module imports the old project packages;
    - game never imports sc2 / burnysc2;
    - driver never imports flow/runtime/planner/agent (or any other internal module);
    - flow never imports runtime;
    - runtime never imports driver (nor agent/api/browser, per ADR-0025 §2);
    - generic upward-import ban covers the rest of the dependency graph.
"""

from __future__ import annotations

import ast
import importlib
import pathlib
from dataclasses import dataclass

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
INTERNAL_PACKAGES = (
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
)

LAYERS: dict[str, int | None] = {
    # core 是组合层：它把 driver 与各引擎层接起来，被 api / run.py 使用。
    # 此前它根本不在受检包里——而它恰好是仓库里最大、最容易长成上帝对象的地方。
    "core": 6,
    "game": 0,
    "mechanics": 1,
    "tactical_map": 1,
    "constraint": 2,
    "planner": 3,
    "flow": 4,
    "runtime": 5,
    "tactics": 5,
    "planning": 5,
    "driver": None,  # special-cased below
    "agent": 6,
    "api": 6,
    "browser": 6,
    # 只读视图层：被 core（组合层，6）消费，本身只许读游戏状态。
    "view": 0,
}

# 允许直接接 driver 的包。这不是豁免，是职责声明：组合层的工作就是接线。
# 名单只能变短，不能变长——多一个名字就意味着多一处引擎层认识真机。
COMPOSITION_PACKAGES = frozenset({"core"})

# 同层之间层级规则管不到（core 与 api/agent/browser 都是第 6 层），而 api 已经 import core，
# 所以 core 反向 import 它们就是环。名单只许变短。
FORBIDDEN_FROM_CORE = frozenset({"api", "agent", "browser"})

# Old project roots (technical route §1: 新项目不 import 旧项目任何模块).
OLD_PROJECT_ROOTS = frozenset({"sc2agent", "sc2_agent", "sc2bot", "solver", "voice", "flow_extension"})


@dataclass(frozen=True, slots=True)
class Violation:
    file: pathlib.Path
    line: int
    module: str
    imported: str
    reason: str

    def __str__(self) -> str:
        rel = self.file.relative_to(REPO_ROOT)
        return f"{rel}:{self.line}: {self.reason} (imports {self.imported!r})"


def imported_roots(tree: ast.AST) -> list[tuple[int, str]]:
    """Absolute imports only: ``import X.Y`` -> X, ``from X.Y import ...`` -> X."""
    roots: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.append((node.lineno, alias.name.split(".")[0]))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.append((node.lineno, node.module.split(".")[0]))
    return roots


def package_of(path: pathlib.Path) -> str:
    rel = path.relative_to(REPO_ROOT)
    return rel.parts[0]


def check_file(path: pathlib.Path) -> list[Violation]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    module = package_of(path)
    violations: list[Violation] = []

    for line, root in imported_roots(tree):
        if root in OLD_PROJECT_ROOTS:
            violations.append(Violation(path, line, module, root, "imports old project code (G1)"))
            continue

        if module == "game" and root in {"sc2", "burnysc2"}:
            violations.append(Violation(path, line, module, root, "game must never import burnysc2 (G2)"))
            continue

        if module == "core" and root in FORBIDDEN_FROM_CORE:
            violations.append(
                Violation(path, line, module, root, "core must not import api/agent/browser (same-layer cycle)")
            )
            continue

        if module == "driver":
            if root in INTERNAL_PACKAGES and root != "game":
                violations.append(
                    Violation(
                        path,
                        line,
                        module,
                        root,
                        "driver may only depend on game internally (ADR-0001)",
                    )
                )
            continue

        if module not in INTERNAL_PACKAGES:
            continue

        if root in INTERNAL_PACKAGES:
            current_layer = LAYERS[module]
            imported_layer = LAYERS[root]
            # driver was handled above; other modules must not import upward.
            if imported_layer is not None and current_layer is not None:
                if current_layer < imported_layer:
                    violations.append(
                        Violation(
                            path,
                            line,
                            module,
                            root,
                            "upward dependency violates ADR-0001 layer graph",
                        )
                    )
            elif imported_layer is None and module not in COMPOSITION_PACKAGES:  # root == driver
                # core 是组合层：它的职责就是把 driver 接到各引擎层上（run.py / api 都通过它）。
                # 除它以外，任何包 import driver 都意味着引擎层偷偷认识了真机。
                violations.append(
                    Violation(
                        path,
                        line,
                        module,
                        root,
                        "only the composition layer wires GamePort; this package must not import driver",
                    )
                )

    return violations


def source_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for relative in INTERNAL_PACKAGES:
        package_dir = REPO_ROOT / relative
        if package_dir.is_dir():
            files.extend(sorted(package_dir.rglob("*.py")))
    tests_dir = REPO_ROOT / "tests"
    if tests_dir.is_dir():
        files.extend(sorted(tests_dir.rglob("*.py")))
    return files


def test_all_packages_are_importable() -> None:
    for package in INTERNAL_PACKAGES:
        importlib.import_module(package)


def test_no_old_project_or_forbidden_imports() -> None:
    violations: list[Violation] = []
    for path in source_files():
        violations.extend(check_file(path))
    assert violations == [], "forbidden imports found:\n" + "\n".join(map(str, violations))


def test_game_has_zero_burnysc2_imports() -> None:
    game_dir = REPO_ROOT / "game"
    violations: list[Violation] = []
    for path in game_dir.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for line, root in imported_roots(tree):
            if root in {"sc2", "burnysc2"}:
                violations.append(Violation(path, line, "game", root, "game imports SC2"))
    assert violations == [], "\n".join(map(str, violations))


def test_g2_direction_cases_are_covered_individually() -> None:
    """Lock the exact G2 directions so a refactor cannot silently widen the check."""
    driver_dir = REPO_ROOT / "driver"
    for path in driver_dir.rglob("*.py"):
        for violation in check_file(path):
            assert "driver" in violation.reason or "G1" in violation.reason
    flow_dir = REPO_ROOT / "flow"
    for path in flow_dir.rglob("*.py"):
        for violation in check_file(path):
            assert violation.imported != "runtime" or "upward" in violation.reason
    runtime_dir = REPO_ROOT / "runtime"
    for path in runtime_dir.rglob("*.py"):
        for violation in check_file(path):
            assert violation.imported not in {"driver", "agent", "api", "browser"}


def test_checker_detects_illegal_imports_from_synthetic_source() -> None:
    """M0-3: an added illegal import must fail the checker (mechanism self-test)."""
    cases = {
        "game": "import burnysc2\n",
        "driver": "from flow import compiler\n",
        "flow": "import runtime\n",
        "runtime": "import driver\n",
        "planner": "import sc2agent\n",
    }
    for module, source in cases.items():
        tree = ast.parse(source)
        roots = imported_roots(tree)
        assert roots, source
        fake_path = REPO_ROOT / module / "__synthetic__.py"
        fake_path.write_text(source, encoding="utf-8")
        try:
            found = check_file(fake_path)
        finally:
            fake_path.unlink()
        assert found, f"checker missed {module!r}: {source!r}"
