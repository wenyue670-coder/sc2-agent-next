#!/usr/bin/env bash
# SC2 Agent Next one-click launcher for Linux/macOS-like environments.
set -euo pipefail
cd "$(dirname "$0")"

echo "=== SC2 Agent Next 一键启动 ==="

if ! command -v python3 >/dev/null 2>&1; then
    echo "[错误] 未找到 python3，请先安装 Python 3.12+。"
    exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "[1/5] 创建虚拟环境..."
    python3 -m venv .venv
    echo "[2/5] 安装依赖（首次较慢）..."
    .venv/bin/python -m pip install --upgrade pip
    .venv/bin/python -m pip install -e ".[dev,driver,api]"
    .venv/bin/python -m pip install pywebview
else
    echo "[1/5] 虚拟环境已存在"
    echo "[2/5] 依赖已安装"
fi

echo "[3/5] 检查 SC2 路径..."
if [ -z "${SC2PATH:-}" ]; then
    # set -e would abort here with only python's stderr; say what the player should do.
    if ! SC2PATH="$(".venv/bin/python" tools/ensure_sc2path.py)"; then
        echo "[错误] 未配置星际争霸 II 路径。请设置 SC2PATH 环境变量，或重新运行并输入含 SC2.exe 的目录。"
        exit 1
    fi
    export SC2PATH
fi
echo "SC2PATH=$SC2PATH"

echo "[4/5] 环境自检..."
.venv/bin/python tools/check_env.py

echo "[5/5] 启动真实对局 + 驾驶舱..."
.venv/bin/python main.py play "$@"

echo "结束。"
