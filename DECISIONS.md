# 补充决策记录（实现过程中落地的决策点）

> 这些是原文档尚未写死、实现时主动补全的决策。若后续评审推翻，应新增 ADR 而不是原地改这里。

## 1. 数据模型技术选型

- `game` 使用 **dataclass + jsonschema**（沿用 M0/M1 已定方向）。
- `flow` / `planner` 的装配/投影描述模型使用 **pydantic v2** 做 schema 校验；运行态对象（GameState、FlowIR）仍用轻量 dataclass，避免运行期重校验。
- `flow` 的 JSON AST 是唯一运行期条件/动作表示，不解析文本 DSL。

## 2. 生产模块投影的 V1 子集

planner 先实现以下 policy 子集，后续再扩展：

- `keep_workers(target)`
- `train_while_affordable(unit, limit)`
- `build_when(type, placement)`
- `expand_when(condition)`

`build_when` 的 placement 缺失时直接不启动；这是 V1 的保守行为（宁可少预测，不猜位置）。

补充（005/ADR-0036）：`build_when` 的语义是**每个 placement 至多一座**。原实现只要付得起钱就每个模拟秒下一次单，同一格上叠十座建筑——在只浪费矿的时候没人发现，接上虫族"建造吃掉一个 drone"之后立刻表现为工人被吃光。

## 3. 分配器 filter 的 V1 扩展

spec-006 的 `filters` 在实现中增加 `regions: [region_id]` 字段，用于表达“候选单位来自哪些区域/来源”。这是对 `source: global|region(name)` 的可执行编码。`Unit.data` 可携带 `{"region": ...}` 供测试与未来 driver 映射使用。

## 4. Runtime 组件顺序

- `FlowRuntimeExecutor` 先实现单 active step 的 Strategy 执行，暂不处理 pause/resume 的复杂恢复。
- `GameSessionController` 先做内存态状态机，进程级 pid/心跳防护留到 M8 接 driver 时补。
- `UnitPool` 以 `unit_ref` 为主键，与 `GameState.UnitInstance.unit_ref` 对齐。

## 5. 内置策略库

V1 策略库先包含：

- `bio_push`：两船兵前压（formup → advance → combat ⇄ advance → retreat → hold）
- `hold_ramp`：守斜坡/守二矿（hold → defend → retreat → hold）

两者都通过 `group_count` 首步等待，不依赖 signals。

## 6. 目录位置说明

工程以本目录（`sc2_agent_next/`）为仓库根，可独立放置（2026-10 已从 Downloads 迁至 `Documents/sc2_agent_next/`）。**权威文档全在工程内**：`docs/adr/`、`docs/plan/`、`docs/spec/`、`docs/release/`、`docs/history/`，以及根目录的 `DECISIONS.md` / `SCOPE.md` / `README.md` / `CHANGELOG.md`。

旧父目录（仓库外的临时工作区）曾经存在一整套文档副本，已按 004 修复方案阶段 4 删除（49 个文件里 44 个逐字节相同，其余 5 个是更旧的快照），只留一个指针 `README.md`。旧父目录不在 git 仓库内，因此那些副本没有独立历史需要保留。

把工程移动为独立仓库时无需改任何文档引用：所有引用都是工程内相对路径。

## 7. 事件日志与投影节拍

- `FlowEventJournal` 是 flow/runtime 状态事件的权威日志（ADR-0024），支持 JSONL 持久化与 replay。
- `ProjectionMonitor` 按 3 游戏秒重算投影；`Projection` 仍由 planner 唯一产生。
- Runtime executor 的“动作去重”以 `(strategy_instance, active_step, slot, type, action, params)` 为 key，并在 group 成员变化或 step 切换时清除缓存允许重发。

## 8. CommandPolicy 落地

`driver/command_policy.json` 是 spec-003 V1 动作到 SC2 ability 的单一映射表。**15 个动作现已全部 `verified`**（`move_to` / `attack_move_to` / `focus_fire` / `hold_position` / `patrol` / `stop` / `follow` / `load` / `unload` / `use_ability` / `cancel` / `train` / `build` / `research` / `morph`），每条都有对应的真机 E2E 记录在 `note` 字段；`follow` 仍是 `software_sim` 语义（用 MOVE 重发模拟）但已实测通过。

`status == "pending"` 的动作会被 `resolve_command` 拒绝并计入 `RealSc2GamePort.last_apply_errors`（可从 `/api/health` 查看），不会静默变成"提交成功"。

## 8.1 设置页与启动参数的边界（005 U3 → ADR-0037）

`/setup` 保存的 `strategy_ref` / `macro_enabled` / `game_seconds` **现在会在启动时生效**，显式传入的命令行参数优先。合并规则是纯函数 `core/user_config.py::resolve_startup_settings`，`run.py` 不再自己判断读哪个值。

- 005 当时的保守做法（只在页面标注"保存后不生效"）已被 ADR-0037 取代：那样能消除"静默忽略"，但消除不了"同一张表单里有些字段生效、有些不生效"的不一致。
- `--no-macro` 优先于 `--macro` 与保存值，脚本永远能强制关闭自动运营。
- `game_seconds` 的 `0` 表示**不限时**。这个哨兵值是必需的：表单原先硬编码 `value="120"` 且 JS 兜底 `|| 120`，任何人点过一次保存就会存下 120——若直接让保存值生效，正常对局会在第 120 秒被掐断。详见 ADR-0037「`game_seconds` 为什么必须改哨兵值」。

## 9. 前端/API 实现方式

- `api/app.py` 用 FastAPI 暴露 `/api/state`、`/api/projection`、`/api/flow`、`/api/command`，并静态托管 `browser/static/`。
- 前端是原生 HTML/CSS/JS 的 live 驾驶舱：概览、地图、生产队列、Flow 状态图；通过 1s 轮询 `/api/state` 展示。
- 无实机时 API 返回 fake 状态，保证 UI 可独立开发/演示；接入 driver 后由 `RuntimeFacade.world` 提供真实 enriched GameState。

## 10. 实机接入

- `driver/sc2_mapping.py` 提供纯函数 `convert_observation` / `convert_bot_state` / `resolve_command`，不依赖 burnysc2 的部分可单测。
- `driver/real_game_port.py` 提供 `probe_environment()` 与 `RealSc2GamePort`；实机验证已通过：
  - `tools/driver_diag.py` → `ping OK`
  - `tools/driver_smoke.py` → 真实对局 `Result.Tie`
  - `tools/driver_loop_test.py` → 收到 57 帧 `RawGameState`（seq 0,4,8,...）
- 当前 `RealSc2GamePort.start()` 是同步阻塞模式（`run_game` 必须在主线程），适合 CLI/脚本；`stop()` 是文档化的 no-op——"停止"由进程边界提供（ADR-0034）。
- `core/game_service.py` 提供常驻服务模式（**已实现**）：父进程 FastAPI + `LiveGameService`，子进程跑完整 `LivePipeline`；快照经队列回传，命令经队列下发并由游戏线程串行执行（请求/响应，不即发即忘），`stop_game()` 终止子进程即真正结束对局。启动方式：`python main.py play --service`，此后 `/api/game/start|stop|status` 可用、可换图换种族。
- `tools/e2e_real.py` 把 `FlowRuntimeExecutor` 接到真实 GameState：`bio_push` 会读取真实单位/建筑状态并更新 active_step / status，前端 Flow 面板可看到真实策略运行情况。
- `flow/submission.py` 实现提交门禁：schema 校验 → 编译 → 含生产时 simulate，未通过不提交。
- 前端真实渲染：`/api/history` 提供矿物/瓦斯/补给曲线，`/api/state` 的建筑/单位被地图选项卡直接绘制。
- planner 投影接入：`tools/e2e_real.py` 基于真实 GameState 调用 `simulate`，通过 `/api/projection` 暴露，前端以虚线叠加显示。
- live 编辑门禁：`flow/editor.py` 只允许装配层 patch（set_param/attach/detach/create_group/release_group/insert/remove/order），提交前走 `FlowSubmissionGate`，失败自动回滚；运行时操作（pause/resume/refill/split）拒绝在装配层编辑。
- 崩溃恢复/历史：runtime recovery 模块（已删除） 保存骨架快照并用最新 GameState 重算派生状态；runtime history 模块（已删除） 提供快照 + flow_events 回放 seek。
- 用户接管：`runtime/user_takeover.py`（A2 从 driver 迁入）通过订单指纹（expected + auto whitelist）识别用户接管；`Intent` 增加 `unit_refs` 字段。
- M7 LLM：`agent/llm.py` 提供 OpenAI 兼容客户端，配置 `OPENAI_API_KEY/OPENAI_BASE_URL/LLM_MODEL` 后接入 NoThinkLLMParser。
- E2E：`tests/e2e/test_scenarios.py` 覆盖 bio_push formup→advance、两 Group 竞争确定性。
- 正式实机 E2E：`tools/e2e_real.py` 已跑通；自 004 修复方案阶段 2 起，它除了结构断言还断言**命令语义**（目标存在、不是 (0,0)、落在 playable_area 内，且被点名的己方单位在若干帧内出现匹配 ability 且 order 目标在吸附容差内）。`tools/e2e_worker_rush_target.py` 用 debug 生成可见敌人，断言 ATTACK 目标≈敌人实际位置。
- 语义断言逻辑放在纯模块 `tools/e2e_semantics.py`，由 `tests/tools/test_e2e_semantics.py` 反向验证（伪造 (0,0)、越界、无单位、敌方单位的 order 等必须判红），因此"负向验证"是常驻测试而不是一次性手工操作。


