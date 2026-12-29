"""主链路模块的体量闸门：表里的数字只允许变小。

core/live_pipeline.py 在一个晚上里长到 1344 行——前置条件解析、变态、资源预检、
attack_move、图层计算、事件跟踪现在都住在同一个文件里，而没有任何机制提醒过一句。

超预算不是"写太多代码"的道德问题，它是一个信号：该拆了。所以这里不设全局上限，
只对现状做棘轮——想让某个数字变大，得先说服自己为什么不拆分。
"""

from __future__ import annotations

import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]

# 需要显式登记的门槛：超过这个行数的主链路文件必须出现在预算表里。
REGISTER_THRESHOLD = 400

# 只在主链路上设闸：工具与测试自己不受约束。
MAIN_PATH_PACKAGES = (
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
    "view",
)

# 写下的是"今天的现实 + 一点点余量"，不是目标。这些数字只允许下调。
BUDGETS: dict[str, int] = {
    # 1438 -> 1264：命令面决定、flow/projection 序列化、state 组装都抽出去了。
    # 1284 -> 1264：宏命令队列抽到 core/macro_queue.py（数量守恒与它自己的不变式）。
    # 1264 -> 1224：接管账本抽到 runtime/takeover.py，投影发布抽到 core/projection.py。
    # 1224 -> 630：A3 把 23 个命令/策略管理方法搬进 core/commands.py + core/strategy_admin.py。
    "core/live_pipeline.py": 630,
    # A3 新模块：真实搬迁行数（含原 docstring），不是目标值；只允许下调。
    "core/commands.py": 650,
    "core/strategy_admin.py": 115,
    "driver/real_game_port.py": 985,
    # 958：指令存档接入后 +11 行。存档逻辑本体在 core/command_archive.py，这里只是开关与追加。
    # 978 -> 836：A6 移除服务定位器（set_* + 模块级全局），AppDeps 收编状态。
    # 836 -> 768：Q5 把只读 payload 组装抽到 api/live_payload.py（/api/live 复用）。
    # 768 -> 670：规划确认、撤销、会话校验独立到 plan_routes 和 session_guard。
    "api/app.py": 670,
    "planner/projection.py": 754,
    # 674 -> 501：五个意图分类启发式搬到 agent/intent_heuristics.py 之后下调。
    "agent/router.py": 521,
    "flow/module_library.py": 619,
    "agent/skills.py": 566,
    # 473 -> 180：T16 把候选生成搬到 runtime/macro_candidates.py、纯 helper 搬到 macro_utils.py。
    "runtime/macro.py": 180,
    "flow/atoms.py": 448,
    "core/game_service.py": 436,
    "runtime/executor.py": 435,
}


def _line_count(path: pathlib.Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def _main_path_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for package in MAIN_PATH_PACKAGES:
        directory = REPO_ROOT / package
        if directory.is_dir():
            files.extend(sorted(directory.rglob("*.py")))
    return files


def _relative(path: pathlib.Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def test_no_main_path_module_exceeds_its_budget() -> None:
    over = [
        f"{_relative(path)}: {_line_count(path)} 行 > 预算 {BUDGETS[_relative(path)]}"
        for path in _main_path_files()
        if _relative(path) in BUDGETS and _line_count(path) > BUDGETS[_relative(path)]
    ]
    assert over == [], "这些模块超出体量预算，先拆分再加功能：\n" + "\n".join(over)


def test_every_large_module_is_registered() -> None:
    """新长出来的大文件必须被显式登记，而不是悄悄变大。"""
    unregistered = [
        f"{_relative(path)}: {_line_count(path)} 行"
        for path in _main_path_files()
        if _line_count(path) > REGISTER_THRESHOLD and _relative(path) not in BUDGETS
    ]
    assert unregistered == [], (
        f"超过 {REGISTER_THRESHOLD} 行却不在预算表里的主链路模块：\n"
        + "\n".join(unregistered)
        + "\n（把它加进 BUDGETS 是一个需要想一下的决定，不是格式问题）"
    )


def test_budget_table_has_no_stale_entries() -> None:
    """文件被删掉或改名时，预算表不能留着幽灵条目。"""
    missing = [name for name in BUDGETS if not (REPO_ROOT / name).is_file()]
    assert missing == [], f"预算表里的这些文件已不存在：{missing}"


def test_budgets_are_not_wildly_loose() -> None:
    """预算要贴着现状，否则棘轮就是摆设。"""
    slack = [
        f"{name}: 预算 {budget}，实际 {_line_count(REPO_ROOT / name)}"
        for name, budget in BUDGETS.items()
        if (REPO_ROOT / name).is_file() and budget - _line_count(REPO_ROOT / name) > 120
    ]
    assert slack == [], "预算比现状宽太多，请下调（棘轮只应该往下走）：\n" + "\n".join(slack)
