"""提交说明与 diff 的一致性检查。

这个仓库出过两次"说明写了、代码没写"：e9338a5 与 cea71fd 都宣称把进攻目标改成了
敌方出生点，而两次的 diff 都没碰那段代码，真机上因此连输八局。这类错误比没做更危险，
因为它会让后来的人按错误前提去规划。

能机械检查的只有一件事：说明里点名的源文件，是否真的出现在这次改动里。剩下的
（"我实现了 X 行为"这类承诺）仍然要人读——工具不假装能替代那一步。

Usage: python tools/commit_audit.py [提交条数]
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PATH_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z0-9_.]+)+\.(?:py|js|json|css|html|md|toml)")


def git(*args: str) -> str:
    result = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, encoding="utf-8")
    return result.stdout


def audit(count: int) -> int:
    flagged = 0
    for sha in git("log", f"-{count}", "--pretty=%H").split():
        message = git("show", "-s", "--pretty=%B", sha)
        changed = set(git("show", "--pretty=", "--name-only", sha).split())
        named = set(PATH_PATTERN.findall(message))
        missing = sorted(name for name in named if name not in changed)
        if not missing:
            continue
        flagged += 1
        subject = git("show", "-s", "--pretty=%s", sha).strip()
        print(f"{sha[:7]}  {subject}")
        print(f"         说明点名但本次未改：{missing}")
    print(f"\n检查了 {count} 条提交，{flagged} 条点到了未修改的文件。")
    print("点名不等于承诺：引用一个文件作为背景是合理的。需要人判断的是「我改了它的行为」这类句子。")
    return flagged


def main() -> int:
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    audit(count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
