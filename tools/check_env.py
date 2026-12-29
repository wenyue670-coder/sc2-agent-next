"""Chinese startup self-check for players.

Checks Python, dependencies, SC2 path and available maps before launching.
Exit code 0 means ready; non-zero means a blocking problem was found.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OK = "[OK]"
FAIL = "[FAIL]"
WARN = "[WARN]"


def main() -> int:
    problems = 0

    print("=== SC2 Agent Next 启动自检 ===")

    py = sys.version_info
    if py >= (3, 12):
        print(f"{OK} Python 版本: {py.major}.{py.minor}.{py.micro}")
    else:
        print(f"{FAIL} Python 版本过低: {py.major}.{py.minor}.{py.micro}，需要 >= 3.12")
        problems += 1

    try:
        import sc2  # noqa: F401

        print(f"{OK} burnysc2 (sc2) 已安装")
    except Exception:
        print(f'{FAIL} 缺少 burnysc2，请运行: pip install -e ".[driver]"')
        problems += 1

    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401

        print(f"{OK} FastAPI / Uvicorn 已安装")
    except Exception:
        print(f'{WARN} 缺少 API 依赖，驾驶舱可能无法启动: pip install -e ".[api]"')
        problems += 1

    from core.user_config import load_config  # noqa: E402
    from driver import probe_environment  # noqa: E402
    from driver.real_game_port import find_sc2_path  # noqa: E402

    saved = load_config()
    if saved.sc2_path and not os.environ.get("SC2PATH"):
        os.environ["SC2PATH"] = saved.sc2_path

    sc2_path = find_sc2_path()
    report = probe_environment(sc2_path)
    if report["sc2_exists"]:
        print(f"{OK} 找到星际争霸 II: {report['sc2_path']}")
    else:
        print(f"{FAIL} 未找到星际争霸 II，请设置 SC2PATH 环境变量")
        problems += 1

    if problems == 0:
        from driver.real_game_port import resolve_auto_map  # noqa: E402

        auto_map = resolve_auto_map(Path(report["sc2_path"]))
        if auto_map:
            print(f"{OK} 找到可用地图: {auto_map}")
        else:
            print(f"{FAIL} 在 {report['sc2_path']}/Maps 下没有找到 .SC2Map 地图")
            problems += 1

    if problems:
        print(f"\n自检未通过，请先解决上述 {problems} 个问题。")
        return 1

    print("\n自检通过，可以启动。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
