# CONTRIBUTING

## 代码范式约定

本项目采用**分层类型约定**，全仓库统一遵守：

| 层 | 类型范式 | 说明 |
|---|---|---|
| 领域/运行态对象 | `dataclass` | `GameState`、`UnitInstance`、`GroupState`、`StrategyRuntimeState` 等高频/不可变对象 |
| 外部契约/配置/API 请求 | `pydantic.BaseModel` | `FlowAssembly`、`ProductionSpec`、API 请求体、配置对象 |
| 跨层传输 | 显式类型/数据类 | 禁止裸 `dict` 在模块间传递业务数据 |

禁止：
- 在运行时用裸 `dict` 表示 Flow action / Intent / 事件；
- 在模块间传递 `**kwargs` 或未类型化的 `Any` 作为核心业务数据；
- 新增“第三套模型”。

## 代码规范

```bash
ruff check .
ruff format --check .
mypy core game mechanics flow planner runtime tactics planning driver agent api view browser/command_runtime scripts/check_wheel.py
```

提交前：

```bash
pre-commit install
```

## 门禁与 CI

- **权威门禁**：`scripts/verify_clean_env.ps1`（全新 venv；ruff / mypy 显式包 /
  pytest / coverage 86% / 离线 benchmark / ADR index）。当前测试数、覆盖率等数字只在
  `docs/STATUS.md` 维护。
- **云端 CI 未启用**（Q3-A 决策，2026-10-18）：`.github/workflows/ci.yml` 只保留为
  `workflow_dispatch` 手动参考，不挂 push/PR，避免一份从未运行的 workflow 假装在保护仓库。
- 改动 ADR 的 front-matter 后运行 `python tools/gen_adr_index.py`；`--check` 会在
  pytest / 本地门禁里失败。文档路径与旧基线数字由 `tests/docs/` 守住。

## 主链路（SCOPE）

只维护并保证这条链路可用：

```text
SC2 → RealSc2GamePort → RawGameState → LivePipeline → GameState（enriched）
    → FlowRuntimeExecutor → Intent → RealSc2GamePort.submit_intents → SC2
```

其他模块视为实验性/参考实现，不承诺维护。

## 测试

```bash
python -m pytest
python tools/e2e_real.py 15
```

真实 E2E 必须断言：
1. 收到真实帧；
2. Flow 有状态；
3. 至少提交过 Intent；
4. 提交 Intent 后出现对应 orders（MOVE/ATTACK 等）。

## Benchmark（给未来的 AI/模型对比）

```bash
python tools/benchmark.py --offline --frames 11
python tools/benchmark.py --compare baseline.json candidate.json
```

同一环境下的 JSON 可长期留存作为基线；换模型/换策略后用 `--compare` 看
winrate / apply_errors / crash 是否退化。
