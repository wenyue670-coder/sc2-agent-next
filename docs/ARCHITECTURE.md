# 架构（一页版）

> 本页只回答“东西在哪、怎么流动、边界是什么”。当前门禁/测试数见 [`STATUS.md`](STATUS.md)，
> 决策理由见 [`adr/README.md`](adr/README.md)，历史审计文档见 [`history/`](history/README.md)。

## 1. 分层与依赖方向

```text
game (0)                 # catalog / GameState / 坐标 / 事件 / 端口协议
  ↑
mechanics, tactical_map (1)   # 种族机制、空间模型
  ↑
constraint (2)                # 约束求解
  ↑
planner (3)                   # 确定性经济/生产投影
  ↑
flow (4)                      # StrategySpec → FlowIR → per-frame executor
  ↑
runtime (5)                   # GroupManager / UnitPool / FlowRuntimeExecutor / 接管账本
  ↑
core (6, 组合层)               # LivePipeline：把以上接到一起
  ↑
agent / api / browser (6)     # 路由、驾驶舱、前端静态资源

driver 是特例：只允许 import game，实现 game.ports.GamePort / Sc2GamePort；
view (0) 只读：把 GameState/投影组装成驾驶舱 payload。
```

`tests/architecture/` 用 AST 检查这些红线（`tests/architecture/test_imports.py`）以及模块体量（`tests/architecture/test_module_budget.py`）。

## 2. 主链路（六个跳点）

```text
SC2
  → RealSc2GamePort（burnysc2；sink = LivePipeline.on_raw_state）
  → LivePipeline.on_raw_state（整帧持锁）
      1. UnitPool.sync_from_state → GroupManager.refresh_views
      2. EventTracker 差分帧事件；接管检测（apply_takeovers）
      3. _ensure_group_and_strategy（GroupBinder）
      4. 需要时 FlowReloader 事务式 reload（失败回滚 + 2s 重试）
      5. FlowRuntimeExecutor.step（每策略独立容错，action 带 instance_id）
      6. macro / projection / tactical / payload 组装
  → Intent
  → RealSc2GamePort.submit_intents
  → SC2
```

驾驶舱只读：`/api/live` 一次返回 `state/flow/projection/history/macro/health`；
写操作走 `/api/command`、`/api/flow/patch`、`/api/game/*`、`/api/tactics/*` 等。

## 3. 端口与并发布线

| 端口 | 位置 | 说明 |
|---|---|---|
| `GamePort` (Protocol) | `game/ports.py` | pipeline 实际读取的面：`start/stop/submit_intents/events/consume_events/read` + `map_geometry/last_result/last_apply_errors` |
| `Sc2GamePort` (ABC) | `driver/game_port.py` | driver 实现契约（`RealSc2GamePort`） |
| `RuntimeSink` | 已删除（A1） | 旧 push 层未接线，sink 现在就是 pipeline 方法 |
| LLM | `agent/llm.py` | 可插拔；未配置 Key 时只有关键词表 |
| `CommandContext` / `StrategyContext` (Protocol) | `core/service_context.py` | CommandService/StrategyAdmin 实际读取的宿主属性（T24/T25）：只读属性 + reload bookkeeping 可写；LivePipeline 仍持锁并做薄委托 |

**锁模型**：`LivePipeline._mutex` 是 **一把 `threading.RLock`**，包住整帧处理与所有
`@_synchronized` 公共入口（API 线程 / 游戏线程共享 pool、groups、editor）。粗粒度但正确；
命令队列化是后续设计（ADR-0031）。瘦委托（`commands`/`strategy_admin`）在锁内再调
pipeline 委托时依赖 RLock 的可重入性。

## 4. 关键模块（重构后）

| 模块 | 职责 |
|---|---|
| `core/live_pipeline.py` | 帧编排、enrich、锁、payload；命令/策略管理只留薄委托 |
| `core/commands.py` | 运行时命令面（expand/build/train/research/cancel/move/attack/scout/macro） |
| `core/strategy_admin.py` | register/apply/patch/list + 自定义策略表 |
| `runtime/flow_reload.py` | 两阶段 reload：compile+preflight → apply；失败由 ReloadSnapshot 回滚（不替换外层表） |
| `core/group_binding.py` | 编组创建/重建/补兵（从 pipeline 抽出的 binder） |
| `flow/sustain_push.py` | 人族集结、进攻、撤退、补兵再战的 Flow 策略；沿用原编译器/执行器 |
| `game/combat.py` + `driver/sc2_mapping.py` | 可选原生基础武器/护盾资料进入 GameState；缺失保留为未知 |
| `runtime/battle_strength.py` + `runtime/battle_decisions.py` | 局部战力评分、有限敌情记忆、波次反馈与回防目标；记忆属于策略变量，沿用取消/重载回滚 |
| `runtime/battle_objectives.py` | 到达失效目标后的有界目标更新；局部可见空与未知分开，优先已观察敌情，其次既有地标，仍服从回防/撤退 |
| `core/strategy_policy.py` | 按积矿/既有产能/波次需求调整持续步兵的生产目标；其它策略配置保持 |
| `runtime/infantry_production.py` + `runtime/infantry_composition.py` | 填满可用步兵生产槽；观察重甲后有限混编，仍通过统一自动批次校验/预算 |
| `runtime/mineral_workers.py` | 为可用闲置工人选择已观察到的本基地矿物；经统一批次预算提交 |
| `runtime/takeover.py` + `runtime/user_takeover.py` | 玩家接管账本 / order 签名检测；单兵交还只通知 unit_taken_over，明确取消才终止策略 |
| `view/state_payload.py` | 只读 payload 组装 + `raw_state_to_payload` |
| `api/live_payload.py` | `/api/live` 与单端点共用的只读 payload |
| `api/providers.py` + `api/app.py AppDeps` | 显式依赖注入（无模块级全局/setter） |
| `tools/benchmark.py` | 离线回放 / 真机矩阵 / compare 回归门禁 |
| `core/service_context.py` | CommandService/StrategyAdmin 的显式宿主 Protocol（只读属性 + 可写 reload bookkeeping）；pipeline 锁/委托不变 |
| `tools/check_budget_ratchet.py` | 只读模块预算棘轮：`--base <ref>` 显式基线，git show + AST 读取 BUDGETS，不猜默认 ref |
| `scripts/verify_clean_env.ps1` | 唯一干净环境门禁：win32+CPython3.12 时套用 `requirements/constraints-win-py312.txt` 安装并验证依赖；无 .git 只跳过 Git 预算棘轮，不影响该约束安装与依赖验证；非目标平台不声称同等锁定验证 |

## 5. 事件与投影

- **事件**：`runtime/event_source.py` 对相邻帧做差分（单位损失/受击/敌人出现），driver
  事件流补归因（ADR-0033/0035）；归因是启发式，模型边界见 `STATUS_KNOWN_LIMITS.md`。
- **投影**：`planner/projection.py` 确定性模拟，经 `mechanics` 读种族规则（虫族幼虫、
  三族补给建筑按 role 选择）；模型不知道的东西以 warning/`model_limits` 显式展示，
  不假装建模（ADR-0036）；投影还会随 payload 发布 assumptions，区分关闭自动运营/仅子集政策，前端只展示不重算（T23）。

## 6. 前端

原生 ES Module + FastAPI。`browser/static/state.js` 每 1s 拉 `/api/live`；5s 慢轮询合并为一个 tick；
Flow payload 可带当前作战判断，前端只做转义展示，不重算作战评分。
隐藏页暂停；`fetchJSON` 带 5s AbortController 超时。地图几何 3s 节流。

## 7. 文档地图

- 现状/门禁：[`STATUS.md`](STATUS.md)（自动生成）
- 已知边界：[`STATUS_KNOWN_LIMITS.md`](STATUS_KNOWN_LIMITS.md)
- 决策：[`adr/`](adr/README.md)　契约：[`spec/`](spec/)　路线：[`plan/`](plan/)
- 历史快照：[`history/`](history/README.md)　版本记录：[`../CHANGELOG.md`](../CHANGELOG.md)
