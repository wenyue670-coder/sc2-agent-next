"""A main-path failure may be handled, but it may not be silent.

This gate exists because the audit behind ADR-0038's round found real ones: four
game commands (train / build / research / morph) wrapped in contextlib.suppress, a
cancel and a use_ability that returned on error, a projection publish that did
'except Exception: pass', and a corrupt config.json that silently reverted to
defaults. Each looked like success from the outside.

The rule is narrow on purpose: catching is fine, recovering is fine, choosing a
fallback value is fine. Swallowing - a handler whose entire body is pass, a bare
return, or continue - is not, because nothing downstream can tell it happened.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The live game path plus everything the cockpit trusts. tools/ and tests/ are
# excluded: diagnostics scripts may legitimately ignore errors.
MAIN_PATH_PACKAGES = ("core", "driver", "flow", "runtime", "api", "agent", "planner", "game", "view")


def _main_path_files() -> list[Path]:
    files: list[Path] = []
    for package in MAIN_PATH_PACKAGES:
        files.extend(sorted((ROOT / package).rglob("*.py")))
    assert files, "main-path packages should not be empty"
    return files


def _is_broad(handler: ast.ExceptHandler) -> bool:
    node = handler.type
    if node is None:
        return True  # bare except
    names = [node] if isinstance(node, ast.Name) else list(getattr(node, "elts", []))
    return any(isinstance(n, ast.Name) and n.id in {"Exception", "BaseException"} for n in names)


def _is_silent(handler: ast.ExceptHandler) -> bool:
    """A body that neither records nor communicates the failure."""
    for stmt in handler.body:
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Return) and stmt.value is None:
            continue
        if isinstance(stmt, ast.Continue):
            continue
        return False  # anything else counts as handling it visibly
    return True


def test_no_silent_broad_except_in_the_main_path() -> None:
    offenders: list[str] = []
    for path in _main_path_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and _is_broad(node) and _is_silent(node):
                offenders.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}")
    assert not offenders, (
        "主链路里出现了静默吞掉异常的处理（只有 pass / 裸 return / continue）。"
        "要么记日志，要么把失败返回给调用方（如 _report_apply_error / {'ok': False}）：\n" + "\n".join(offenders)
    )


def test_no_suppressed_exceptions_in_the_main_path() -> None:
    """contextlib.suppress(Exception) is the same silence with nicer syntax.

    It used to wrap the four commands that actually reach SC2, so a train or build
    that threw simply never happened - while submit_intents still reported success.
    """
    offenders: list[str] = []
    for path in _main_path_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.With):
                continue
            for item in node.items:
                call = item.context_expr
                if not isinstance(call, ast.Call):
                    continue
                func = call.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name != "suppress":
                    continue
                if any(isinstance(a, ast.Name) and a.id in {"Exception", "BaseException"} for a in call.args):
                    offenders.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}")
    assert not offenders, "主链路不得用 contextlib.suppress(Exception) 吞掉失败：\n" + "\n".join(offenders)


def test_the_gate_actually_catches_a_silent_handler() -> None:
    """A gate that cannot fail is not a gate: prove it flags the shapes we removed."""
    silent = [
        "try:\n    f()\nexcept Exception:\n    pass",
        "try:\n    f()\nexcept Exception:\n    return",
        "try:\n    f()\nexcept:\n    pass",
        "try:\n    f()\nexcept (ValueError, Exception):\n    pass",
    ]
    for source in silent:
        handler = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ExceptHandler))
        assert _is_broad(handler) and _is_silent(handler), source

    visible = [
        "try:\n    f()\nexcept Exception:\n    logger.warning('x')",
        "try:\n    f()\nexcept Exception as exc:\n    return {'ok': False, 'error': str(exc)}",
        "try:\n    f()\nexcept Exception:\n    raise",
        "try:\n    f()\nexcept Exception:\n    placement = None",
    ]
    for source in visible:
        handler = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ExceptHandler))
        assert not _is_silent(handler), source

    narrow = "try:\n    f()\nexcept KeyError:\n    pass"
    handler = next(n for n in ast.walk(ast.parse(narrow)) if isinstance(n, ast.ExceptHandler))
    assert not _is_broad(handler), "只吞一个具体异常是有意的窄捕获，不在本闸门范围内"


# --- 第二类沉默：命令"成功"了，却没有一句能给玩家看的话 ------------------------

COMMAND_RESULT_FILES = ("core/live_pipeline.py", "core/game_service.py")


def _command_functions(tree: ast.AST) -> list[ast.FunctionDef]:
    """对外产生指令结果的函数：*_now、runtime_handler，以及它们的两个私有帮手。"""
    names = {"runtime_handler", "_morph_from_mother", "_start_prerequisite"}
    return [
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and (n.name.endswith("_now") or n.name in names)
    ]


def test_every_command_result_says_something_to_the_player() -> None:
    """返回 {"ok": True} 但没有 message，前端只能退回显示动作名。

    真机上出现过：玩家点「造星港」，界面回了两个字 "runtime_op"。执行层其实知道
    发生了什么，只是没说。这条闸把"说不说"变成机械检查——共修好 9 处。
    """
    offenders: list[str] = []
    for rel in COMMAND_RESULT_FILES:
        path = ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in _command_functions(tree):
            for node in ast.walk(fn):
                if not (isinstance(node, ast.Return) and isinstance(node.value, ast.Dict)):
                    continue
                keys = {str(k.value) for k in node.value.keys if isinstance(k, ast.Constant)}
                if not ({"message", "error"} & keys):
                    offenders.append(f"{rel}:{node.lineno} ({fn.name}) keys={sorted(keys)}")
    assert offenders == [], "这些指令结果既没有 message 也没有 error，玩家那边只会看到内部动作名：\n" + "\n".join(
        offenders
    )
