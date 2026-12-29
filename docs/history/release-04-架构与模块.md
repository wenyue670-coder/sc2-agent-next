> **历史快照**（2026-10-18 移入 docs/history/）：旧架构图已被 docs/ARCHITECTURE.md 取代。
> 现状见 [STATUS.md](../STATUS.md)，架构见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

# 04 架构与模块

## 依赖方向

```text
game
 ↑
tactical_map / mechanics
 ↑
constraint
 ↑
planner
 ↑
flow
 ↑
runtime
 ↑
agent / api / browser

driver 只依赖 game，实现 GamePort
```

## 核心流程

### 实机状态流

```text
SC2
  ↓ burnysc2
RealSc2GamePort
  ↓ RawGameState
LivePipeline（core/live_pipeline.py）
  ↓ LayerComputer → Enriched GameState
FlowRuntimeExecutor / planner
  ↓ Intent
RealSc2GamePort.submit_intents
  ↓
SC2 / 前端 / HUD
```

### 指令流

```text
用户输入
  ↓
agent/router
  ↓ flow_patch / runtime_op
FlowEditor / runtime_handler
  ↓
FlowRuntimeExecutor / SC2 submit_intents
```

## 关键组件

| 组件 | 位置 | 作用 |
|---|---|---|
| LivePipeline | `core/live_pipeline.py` | 主链路唯一编排器 |
| GameCatalog | `game/catalog` | 三族数据注册表 |
| FlowCompiler | `flow/compiler.py` | 编译 FlowAssembly → FlowIR |
| FlowSubmissionGate | `flow/submission.py` | validate+compile+simulate |
| FlowEditor | `flow/editor.py` | live 装配层编辑 |
| TaskAllocator | `runtime/allocator.py` | spec-006 分配 |
| GroupManager | `runtime/group_manager.py` | 兵权组生命周期 |
| RuntimeRecovery | `runtime/recovery.py` | 崩溃恢复 |
| HistoryService | `runtime/history.py` | 快照+事件回放 |
| LiveGameService | `driver/live_service.py` | 多进程常驻服务 |
| RealSc2GamePort | `driver/real_game_port.py` | SC2 实机适配 |
| UserTakeoverDetector | `driver/user_takeover.py` | 用户接管识别 |
