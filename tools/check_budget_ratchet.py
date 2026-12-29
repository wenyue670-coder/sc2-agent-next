"""Read-only budget ratchet comparison against an explicitly named Git baseline (T28).

``tests/architecture/test_module_budget.py`` only pins today's absolute budgets.  This tool
answers the reviewer question "did anyone raise a budget relative to <base>?" by reading the
baseline version of that file with ``git show <ref>:...`` and extracting ``BUDGETS`` with
``ast`` - the baseline source is never executed.

Rules:
- a module that still exists may not have a higher budget than at the baseline;
- dropping an entry for a still-existing module is a raise by another name and fails;
- removing an entry for a file that itself was deleted is allowed.

The base ref is required.  This tool never guesses ``HEAD^`` or any default, because that
would silently compare the wrong range on branches, merge commits and source ZIP exports.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
BUDGET_TEST = "tests/architecture/test_module_budget.py"

EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_ERROR = 2


def parse_budgets_source(source: str, *, label: str = "<source>") -> dict[str, int]:
    """Extract the module-level ``BUDGETS`` dict literal without executing the source."""
    tree = ast.parse(source, filename=label)
    value: object | None = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "BUDGETS":
            value = ast.literal_eval(node.value) if node.value is not None else None
            break
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "BUDGETS" for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            break
    if not isinstance(value, dict):
        raise ValueError(f"BUDGETS dict literal not found in {label}")
    budgets: dict[str, int] = {}
    for path, budget in value.items():
        if not isinstance(path, str) or not isinstance(budget, int):
            raise ValueError(f"BUDGETS in {label} must map str -> int, got {path!r}: {budget!r}")
        budgets[path] = budget
    return budgets


def compare_budgets(
    base: dict[str, int],
    current: dict[str, int],
    *,
    existing_files: set[str],
    base_ref: str,
) -> list[str]:
    """Return human-readable violations of the ratchet against ``base_ref``."""
    problems: list[str] = []
    for path, base_budget in sorted(base.items()):
        if path in current:
            if current[path] > base_budget:
                problems.append(f"{path}: budget raised vs {base_ref}: {base_budget} -> {current[path]}")
            continue
        if path in existing_files:
            problems.append(f"{path}: budget entry removed vs {base_ref} while the module still exists")
        # The module itself is gone: removing its entry is the allowed cleanup path.
    return problems


def _git_show(ref: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "show", f"{ref}:{BUDGET_TEST}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or f"exit code {completed.returncode}"
        raise RuntimeError(f"git show {ref}:{BUDGET_TEST} failed: {detail}")
    return completed.stdout


def _current_source() -> str:
    return (REPO_ROOT / BUDGET_TEST).read_text(encoding="utf-8")


def _existing_files(paths: set[str]) -> set[str]:
    return {path for path in paths if (REPO_ROOT / path).is_file()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare current module budgets against an explicitly named Git baseline.",
    )
    parser.add_argument(
        "--base",
        required=True,
        metavar="REF",
        help="explicit git ref to compare against (e.g. a commit hash or tag; never guessed)",
    )
    args = parser.parse_args(argv)
    try:
        base = parse_budgets_source(_git_show(args.base), label=f"{args.base}:{BUDGET_TEST}")
        current = parse_budgets_source(_current_source(), label=BUDGET_TEST)
        problems = compare_budgets(base, current, existing_files=_existing_files(set(base)), base_ref=args.base)
    except (OSError, RuntimeError, SyntaxError, ValueError) as exc:
        print(f"budget ratchet ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if problems:
        print(f"budget ratchet FAILED against base {args.base}", file=sys.stderr)
        for problem in problems:
            print(f" - {problem}", file=sys.stderr)
        return EXIT_VIOLATION
    print(f"budget ratchet OK vs {args.base}: {len(current)} current entries, none raised, no live entry dropped")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
