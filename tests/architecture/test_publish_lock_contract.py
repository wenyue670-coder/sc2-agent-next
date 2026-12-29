"""发布锁的源码契约（006 P1-1）。

运行时测试能证明 history 的 append 持锁，但证明不了"赋值语句本身在锁内"——那是源码结构
问题。这里用 AST 查：凡是被 API 读到的字段，任何写操作都必须位于 with self._lock 里。
"""

from __future__ import annotations

import ast
import pathlib

SOURCE = pathlib.Path(__file__).resolve().parents[2] / "core" / "live_pipeline.py"
PUBLISHED = {"latest_state", "latest_flow", "latest_projection"}
HISTORY_METHODS = {"append", "pop", "clear", "extend", "insert"}


def _is_self_lock(item: ast.withitem) -> bool:
    ctx = item.context_expr
    return (
        isinstance(ctx, ast.Attribute)
        and ctx.attr == "_lock"
        and isinstance(ctx.value, ast.Name)
        and ctx.value.id == "self"
    )


def _is_self(node: ast.AST) -> bool:
    return isinstance(node, ast.Name) and node.id == "self"


def _mutations(tree: ast.AST) -> list[tuple[ast.AST, str]]:
    """Every write to a published field: an assignment to self.X, or self.history[...].append()."""
    found: list[tuple[ast.AST, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr in PUBLISHED and _is_self(target.value):
                    found.append((node, f"self.{target.attr} = ..."))
        if isinstance(node, ast.Attribute) and node.attr in HISTORY_METHODS:
            inner = node.value
            if (
                isinstance(inner, ast.Subscript)
                and isinstance(inner.value, ast.Attribute)
                and inner.value.attr == "history"
                and _is_self(inner.value.value)
            ):
                found.append((node, f"self.history[...].{node.attr}(...)"))
    return found


def test_published_state_is_only_written_under_the_publish_lock() -> None:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    violations: list[str] = []
    for node, what in _mutations(tree):
        current: ast.AST | None = parents.get(node)
        guarded = False
        while current is not None:
            if isinstance(current, ast.With) and any(_is_self_lock(item) for item in current.items):
                guarded = True
                break
            current = parents.get(current)
        if not guarded:
            violations.append(f"line {getattr(node, 'lineno', 0)}: {what} 不在 with self._lock 里")
    assert violations == [], "被 API 读到的字段必须在发布锁内写：\n" + "\n".join(violations)


def test_the_scanner_actually_finds_the_writes() -> None:
    """守卫的守卫：AST 写错时这个测试会先红，而不是让上面那条永远为真。"""
    found = _mutations(ast.parse(SOURCE.read_text(encoding="utf-8")))
    labels = [what for _, what in found]
    assert any(w.startswith("self.latest_state") for w in labels), labels
    assert any(w.startswith("self.history[") for w in labels), labels
