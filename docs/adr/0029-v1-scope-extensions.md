---
status: 已实现（追认）
date: 2026-08-20
---

# ADR-0029：V1 实际范围扩展的追认

- 状态：已实现（追认）
- 日期：004 修复方案阶段 4
- 相关：`SCOPE.md`、`docs/plan/001-technical-route.md`、`docs/plan/004-remediation-plan.md`

## 背景

原始 V1 范围写的是"只做人族（terran）主链路"。实际实现已经超出这个范围：三族工人冲锋/宏运营、语音输入、规划工作台、战术生成与编辑等都已落地并对用户可见。范围漂移本身不是错误——错误是**漂移没有记录**：文档说 V1 只有人族，代码却支持三族，读者无法判断哪个是真的，也无法判断"没做完"和"没打算做"的区别。

## 决定

追认以下已实现项属于 V1 范围，并明确各自的成熟度：

| 项目 | 状态 | 边界 |
|---|---|---|
| 三族 `worker_rush` / 宏运营命令 | 已实现 | 单位类型来自 catalog，按 race 选择；race 专属机制见下 |
| 语音输入（ASR）与语音指令 | 已实现 | 依赖外部 ASR 服务；无密钥时自动降级为文本 |
| 规划工作台（地图/生产建议） | 已实现 | 建议由 LLM + 确定性投影产生，应用前需用户确认 |
| 战术生成与可视化编辑 | 已实现 | 生成结果必须过 `FlowCompiler` 静态闸才能附加 |
| race 机制（build/train/supply 判定） | 已实现 | 全部由 catalog 数据驱动（`GenericRaceMechanics`）；P/Z 的特殊机制（虫族幼虫经济、星灵折跃时序）**未建模** |

## 边界

- 追认不等于"完成"：P/Z 的种族特殊机制未建模，投影对它们只有 catalog 级精度，这条写在 `SCOPE.md`。
- 事件类原子（`engaged`/`under_attack`/`event_occurred`/`user_cancel`）在 live 下未供给数据，恒为 False，见 spec-003 §4.5 依赖表。
- `/api/game/*`（换图/远程启停）不属于已实现范围，见 ADR-0032。

## 反例

- ❌ 在文档写"V1 仅人族"，同时在 UI 里提供三族选择。
- ❌ 用 `TerranMechanics()` 处理 protoss 对局（阶段 5 已修）。
- ❌ 声称"支持三族"而不说明 P/Z 的机制精度差异。

## 验收标准

1. `SCOPE.md` 与 `README.md` 的能力清单与本表一致；
2. `tests/runtime/test_live_pipeline_hygiene.py` 断言 LivePipeline 按 `config.race` 选择机制；
3. 全仓不存在"V1 仅 terran"之类与实现相反的表述。
