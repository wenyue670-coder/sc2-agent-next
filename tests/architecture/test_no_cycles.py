"""包依赖必须无环（ADR-0001 的隐含前提）。

层级规则只禁"向上依赖"，同层互相 import 是允许的——那正是最容易悄悄形成循环的地方。
这里直接建图跑 Tarjan 强连通分量：任何长度大于 1 的分量就是环。
"""

from __future__ import annotations

import ast
import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
PACKAGES = (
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


def _internal_imports(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots & set(PACKAGES)


def package_graph() -> dict[str, set[str]]:
    edges: dict[str, set[str]] = {pkg: set() for pkg in PACKAGES}
    for pkg in PACKAGES:
        directory = REPO_ROOT / pkg
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            edges[pkg] |= _internal_imports(tree) - {pkg}
    return edges


def _strongly_connected(edges: dict[str, set[str]]) -> list[list[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: dict[str, bool] = {}
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0

    def visit(node: str) -> None:
        nonlocal counter
        index[node] = low[node] = counter
        counter += 1
        stack.append(node)
        on_stack[node] = True
        for neighbour in edges[node]:
            if neighbour not in index:
                visit(neighbour)
                low[node] = min(low[node], low[neighbour])
            elif on_stack.get(neighbour):
                low[node] = min(low[node], index[neighbour])
        if low[node] == index[node]:
            component: list[str] = []
            while True:
                popped = stack.pop()
                on_stack[popped] = False
                component.append(popped)
                if popped == node:
                    break
            components.append(component)

    for pkg in edges:
        if pkg not in index:
            visit(pkg)
    return components


def test_package_graph_has_no_cycle() -> None:
    edges = package_graph()
    cycles = [sorted(c) for c in _strongly_connected(edges) if len(c) > 1]
    assert cycles == [], "包之间出现循环依赖：\n" + "\n".join(" <-> ".join(c) for c in cycles)


def test_the_graph_is_not_trivially_empty() -> None:
    """守卫的守卫：解析失败会得到一张空图，那样上面的测试永远为真。"""
    edges = package_graph()
    assert edges["api"] >= {"core", "runtime"}, edges["api"]
    assert edges["driver"] <= {"game"}, edges["driver"]
