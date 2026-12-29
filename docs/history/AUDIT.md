> **历史快照**（2026-10-18 移入 `docs/history/`）：内容反映当时状态，勿作为现状引用。
> 现状见 [STATUS.md](../STATUS.md)，架构见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

# 代码审计结论（开发玩家向功能前）

> 审计时间：玩家路径逐条实跑（P0）与真实快照回放（P1）后重跑。**基线（2026-09 重测，含 006 修复批 0–7 的 P2 部分）：`python -m pytest` 790 passed, 0 failed, 3 skipped**（3 个 skip 是环境/采样记录性跳过，另有 2 个 tmp_path ACL 环境 error）；`ruff` / `mypy`（246 源文件，**0 error**）全绿；前端纯逻辑断言 + 渲染转义行为断言 + 浏览器级驾驶舱自检。历史基线为 564 passed / mypy 191 源文件。
>
> 真机 E2E **已在 flow 编译器与执行器改动（hot 参数语义）之后重跑**（SC2 `Base97579`，图 `AcropolisLE`），C1 五条全部 **PASS**；此前另加跑过 `e2e-micro` 以覆盖 `focus_fire` / `use_ability` 的下令路径修复。实测值如下：
>
> | 场景 | 实测 |
> |---|---|
> | `e2e 15 --strategy-ref worker_rush --race terran` | frames=84，regions=12，own_start=(33.5, 138.5)，enemy_starts=1，intents 1/1 匹配，`target_violations=0`、`unmatched=0` |
> | 同上 `--race protoss` | frames=84，regions=12，own_start=(142.5, 33.5)，intents 1/1 匹配，`target_violations=0`、`unmatched=0` |
> | 同上 `--race zerg` | frames=84，regions=12，own_start=(142.5, 33.5)，intents 1/1 匹配，`target_violations=0`、`unmatched=0` |
> | `e2e-worker-rush 20 --race terran` | frames=113，`attack_targets_checked=54`，**54/54** order 匹配，`target_violations=0`、`unmatched=0`；最近攻击目标 (33.5, 138.6) 与敌方出生点距离 **0.00** |
> | `e2e-events 30 --race terran` | frames=168，`peaceful_frames=0`，观察到 `enemy_entered_vision` / `enemy_lost` / `engaged` / `engagement_started` / `took_damage` / `unit_lost` 六类，归因 `attacker_types=['zerg/zergling']`，且全部抵达运行中的策略 |
> | `e2e-micro 20`（参考级，本轮特意加跑） | **PASS**：`focus_fire` 与 `use_ability` 在真机上仍然生效，确认坐标目标修复没有破坏既有的单位目标路径 |
>
> 原始输出留在 `artifacts/c1-regression-5.log`（`artifacts/` 不入库、不入发行包）；更早几轮在 `c1-regression-4/-3/-2/(无后缀).log`。折跃与气矿的测量原始输出在 `measure-warp-all.log` / `measure-gas.log`。
>
> `tests/` 与 `.github/workflows/ci.yml` 已由 revert 恢复，门禁重新生效（见 ADR-0030 测试资产政策）。
>
> 环境注记（**本轮在两种令牌下各跑一次，确证这 4 项非绿由环境造成**，不是代码缺陷，且**不得为了变绿放松断言**，见 ADR-0030）：
>
> - 受限令牌下：`tests/game/test_map_registry.py::test_scan_and_group_maps` 与 `tests/api/test_app.py::test_setup_config_route` 报 `PermissionError`（1 failed + 1 error），`tests/core/test_game_service.py` 的 2 个用例自我 skip，完整结果 `442 passed, 2 skipped, 1 failed, 1 error`。
> - 根因这次定位到了具体机制：Python 3.13 起 Windows 上 `os.mkdir(path, 0o700)` 会真的落成 owner-only ACL，而受限令牌把自身 SID 降级为 deny-only，于是进程**连自己刚创建的临时目录都写不进去**。实测 `tempfile.mkdtemp()` 之后写文件立刻 `PermissionError`，且**与目录位置无关**（改到工作区路径同样失败）。这同时解释了为什么同一环境下 burnysc2 一局都开不起来——`SC2Process` 每次启动都要建临时目录。
> - 正常令牌下的同一份代码：`531 passed, 0 failed, 0 skipped`，4 项全部转绿。这一结论已**四轮独立复现**（464 / 520 / 525 / 531），可以当作定论而不是猜测。
>
> 005 起新增两道前端门禁（都在 pytest 里，node 缺失则 skip）：`tests/frontend/test_frontend_format.py` 断言驾驶舱的纯决策逻辑（19 组断言），`tests/frontend/test_frontend_syntax.py` 用 `node --check` 扫过每个前端模块——在此之前前端语法错误可以在门禁全绿的情况下发布，只表现为白屏。

## 结论

当前代码已修复审计发现的关键阻断问题，并跑通真实 SC2 E2E。仍有一些非阻断偏差和后续玩家向功能待做，但作为基础已经稳定。

## 已修复/改善

- **设置页保存值不再被静默丢弃（ADR-0037，005 U3 的真人拍板结果）**：`strategy_ref` / `macro_enabled` / `game_seconds` 启动时生效，命令行参数优先；合并逻辑收敛到纯函数 `core/user_config.py::resolve_startup_settings`，由 15 组断言覆盖。其中 `game_seconds` 改用 `0`=不限时的哨兵值——表单原先硬编码 `value="120"` 且 JS 兜底 `|| 120`，若不改，让保存值生效就等于给每个点过保存的玩家埋了一颗“第 120 秒强制结束对局”的雷。

- **Flow 提交门禁**：production_sequence 存在时必须提供 initial_state，否则拒绝（G4）。
- **Planner 种族硬编码**：移除 `terran/scv` / `terran/command_center` 等硬编码，改为从 catalog 按 race/role 查找。
- **FlowRuntimeExecutor 核心语义**：
  - `strategy_elapsed` / `step_elapsed` 基于保存起始时间；
  - `on_exit="release"` 释放 Group；
  - step locals 初始化；
  - `LOOP_LIMIT` 检查。
- **Flow action → Intent → SC2 命令链路**：
  - `runtime/action_intent.py` 转换 action 为 `Intent`；
  - `tools/e2e_real.py` 已把 Flow 动作提交给 `RealSc2GamePort.submit_intents`。
- **GroupManager 接入 TaskAllocator**：
  - `create_group_from_pool` / `refill_from_pool` 使用分配器；
  - live 脚本不再手动取前 N 个 free 单位。
- **崩溃恢复**：
  - 快照保存 FlowIR；
  - `restore` 支持从空 executor 重建 Strategy。
- **会话控制**：API 的 `/api/game/start|stop|status` 已接入 `GameSessionController`，并已由 `--service` 常驻模式真正接线（父进程 FastAPI + 子进程完整 pipeline，ADR-0034）；默认单进程模式下 `run_game` 阻塞主线程，这三个端点会明确返回"未配置 live game service"而不是假成功。ADR-0032 的"推迟二期"决定已由 ADR-0034 取代。
- **指令层不再执行玩家明确禁止的事（ADR-0038）**：`别前压` / `不要开矿` 曾因纯子串匹配被当成肯定句执行，`前压是什么意思` 会真的前压，`生成一个虫族扩张的战术` 会直接下令开矿。现加否定闸与提问闸（词汇化否定如 `别冲` 仍归 hold_ramp），提问改由技能目录自答（无需 LLM）；37 行表驱动契约 + 红线断言「含否定词的消息不得产生 flow_patch / runtime_op」。
- **未生效的游戏指令不再算成功**：`train` / `build` / `research` / `morph` 曾包在 `contextlib.suppress(Exception)` 里，抛异常即静默丢弃；`cancel` / `use_ability` 出错直接 return。现全部经 `_report_apply_error` 进 `last_apply_errors`。新增 AST 闸门 `tests/core/test_no_silent_failures.py` 禁止主链路再出现「只有 pass / 裸 return」的异常处理，并自带反向用例。
- **投影的经济常量改为真机实测（ADR-0036 更新）**：`MINERALS_PER_WORKER_PER_SECOND` 0.7 → **0.9**、`LARVA_SPAWN_SECONDS` 11.0 → **9.9**、幼虫不再从 0 起算（开局实测 3 只）。断言要求模型总收入落在两次长窗口实测的 10% 以内，并附元断言确保旧值会判红。
- **驾驶舱可以看见「将要建在哪」**：`build_started` 投影事件补上落点，地图以虚线画出计划建筑（无落点的计划不画，避免在真实坐标上画出不会出现的建筑）。
- **编译器/提交门禁校验**：提交时校验 type_ref 存在、`(slot,type)` 粒度、share 总和 >100 拒绝。
- **Driver 命令覆盖**：补充 `patrol` / `focus_fire`；不再乱命令任意单位。
- **其他**：
  - LayerComputer 从 catalog `layers_provided` 读取 power 半径；
  - Constraint 重叠检查包含 `GameState.buildings`；
  - `has_building` / `enemy_visible_in` / `unit_count` 语义修正；
  - `UserTakeoverDetector` 不再把 MOVE/ATTACK 当作 auto-order；
  - API fake 数据带 `source: "fake"`；
  - 前端重构为卡片式驾驶舱。

## 以玩家身份实操（本轮新增）

不是测接口，是**开一局真的玩**：看局势、下判断、用聊天框打字下令、再看结果（`tools/play_session.py`）。这是唯一能回答「用起来怎么样」的验证方式，也确实抓到了别的手段抓不到的东西。

**第一局的实录**：

```
[182s] 我说 造兵 → 你想训练什么单位？
[238s] 我说 造兵 → 你想训练什么单位？
…四分钟里问了七次，七次同样的反问
[459s] 矿 5290，兵 8，纹丝不动
```

每一次反问单独看都站得住，**合起来就是玩不下去**。「造兵」的意图毫无歧义，只有兵种是空的，而 `MacroConfig` 里本来就存着每个种族的基础兵种——没有任何代码愿意去查。

已修：空 `type_ref` 表示「本种族的常规兵」，由 `runtime.macro.race_army_type()` 解析，回答里点名选了什么（「好的，训练枪兵」）。单说「训练」仍然追问——那个词也涵盖农民，猜错就是花玩家的钱。**复玩验证**：四次「造兵」全部执行，兵力 0 → 10，超过 macro 自身上限 8，证明手动指令确实起了作用。

**顺带发现一处死代码**：`_llm_select_skill` 全仓只有定义没有调用，而 README 第 202 行明写这个功能存在——本地关键词表里没有的说法会直接掉进闲聊。已接线。两个测试此前在给它虚假信用：其中一个用「帮我占领二矿」，而「二矿」本身就是本地关键词，本地表直接答了，LLM 路径根本没走到。

## 前端点击级验证（本轮新增）

此前所有验证都走 API：路径有效果、面板会渲染。**但这些都证明不了页面上的按钮真的接到了那些路径**——一个坏掉的 onclick 能让本仓库既有的每一项检查全部通过，而玩家看到的"我点了没反应"和后端健康时长得一模一样。

`tools/cockpit_interact.js` 用 CDP **真实点击**驱动：6 个标签页、10 个图层开关、快捷指令按钮、聊天框。结果 14/14，全程 0 console 错误、0 未捕获异常。

> **方法论上的一个坑，值得记**：首版断言"10 个图层开关都让 canvas 变了"，看起来漂亮但**毫无意义**——游戏是活的，单位每帧都在动，canvas 本来就一直在变。加了对照组（同样时长不点任何东西）后实测 `baseline changed 4/4`。现在改为先测基线，基线非零时改用**颜色探针**（每个图层画自己特有的颜色）。

### 由此发现的死开关（本轮引入，已处理）

`未来建筑` 图层**在正常游玩中永远画不出东西**：`planned_buildings` 来自带落点的 `build_started` 投影事件，而 live 投影的生产规格只有 `keep_workers`，没有任何建造模块，因此永远不产生落点。开关能开、开了没反应——正是 005 花一轮消灭的那类控件。

已让两个数据驱动图层显示条数：`未来建筑（暂无）` / `单位集群 (1)`。**空是信息，沉默才是故障**。

**更深一层的缺口记在这里，本轮不修**（属投影语义而非前端）：投影不建模自动运营必然会造的建筑，所以它的补给曲线对"会不会卡补给"是偏乐观的。要修需要给 live 投影喂一份含补给/生产建筑的 ProductionSpec。

### 交付面三项（本轮全部实测）

| 项 | 结果 |
|---|---|
| `start.bat` 一键启动 | ✅ 干净副本实跑：建 venv → 装齐依赖（含 pywebview）→ 解析 SC2 路径 → 自检全绿 → exit 0。工具 `tools/launcher_check.py` |
| pywebview 桌面悬浮窗 | ✅ 进程存活，Windows 报告可见窗口 `SC2 HUD`，无 stderr |
| 浏览器不支持语音时的降级 | ✅ 删掉 Web Speech 全局后点麦克风：提示「当前浏览器不支持语音识别，请选择云端模式」，按钮不卡在聆听态，0 未捕获异常 |

**由此发现并修掉的启动器缺陷**：`start.bat` 把 SC2 路径解析放进 `for /f`，随后用 `if errorlevel 1` 判失败——**实测确认 `for /f` 不传递内层退出码**，该分支永远不触发。没装 SC2 的玩家看不到为他们写的那条提示，而是带着空 SC2PATH 继续、在两步之后撞出一个更难懂的错。同批修掉：`pip install` 失败不再直接穿过去留下半装好的 venv；步骤编号 1,2,2,3,4,5 → 1..5。

### 语音与悬浮窗（接口层）

- `/api/voice` 文本路径正常（`前压` → `flow_patch` → bio_push）。
- 云端 ASR 未配置时诚实报错：`ASR failed: Cloud ASR is not configured`。
- `/api/overlay/open` 在纯 API 服务器下正确回报 `overlay opener not configured`（该 opener 只由 `main.py play` 注册）。
- **仍未验**：浏览器 Web Speech 语音输入（无头环境无法模拟麦克风）、pywebview 桌面窗口的实际弹出。

## 玩家路径逐条实跑（P0，本轮）

用 `tools/player_paths_check.py` 对着真实对局**验效果而不是验状态码**（既有的 `ui_human_sim` 只断言 HTTP 200 与字段存在，那正是本项目一路在打的"报了成功但没做事"）。16 项里 14 项一次通过，另 2 项是**工具自己写错**（`/api/tactics/apply` 需要在 body 里带 strategy；service 模式下 10 秒客户端超时太紧）。

| 路径 | 结果 |
|---|---|
| 设置页保存 → 重启生效（ADR-0037） | ✅ 不带任何命令行开关启动，保存的策略与自动运营均生效；显式 `--game-seconds` 正确覆盖保存值 |
| 自动运营造工/补给/兵营/造兵/开矿 | ✅ 480 秒局：兵营 1、枪兵 8、基地 2、人口 28/42 |
| 快捷指令 前压 / 暂停 / 恢复 | ✅ 前压真的挂上策略；暂停/恢复**被拒时现在会说明原因**（见下） |
| 地图点击下令 | ✅ 被点名单位真的收到 MOVE order |
| 战术工作台 生成→应用→列出 | ✅ |
| 规划工作台 advise→apply→rollback | ✅（service 模式下 rollback 是串行队列命令，较慢但有界） |
| service 模式 开局/换种族/停止 | ✅ 网页开局后 `players.race=zerg`，停止后 `session=stopped` |
| 图层数据 / HUD | ✅ 浏览器级 0 console 错误、0 未捕获异常 |

**这轮抓到并修掉的**：暂停一个已 FAILED 的策略只返回光秃秃的 `{"ok": false}`，驾驶舱显示"操作失败"四个字、玩家无从知道原因（隔壁 `refill_group` 一直是有原因的）。现在会说「策略 'main' 当前状态是 FAILED，只有 RUNNING 的策略才能暂停」。

## 全栈可用性验证（浏览器级，本轮新增）

真实对局 + 驾驶舱 + HUD 已用 headless Edge 通过 CDP 实测：**0 console 错误、0 未捕获异常**，canvas 确实绘制，10 个图层开关齐全，Flow 分支图在多步策略下渲染出 5 步 6 边（`▶ formup ● → advance done：FORMED` …），六类战斗事件抵达策略，HUD 同样正常。工具留在 `tools/cockpit_check.js`。

**这轮验证抓到一个纯靠单元测试永远发现不了的缺陷**：开着 `--macro` 时，1750 矿、人口死卡 13/13、0 座补给站——自动运营从不补给。根因是补给分支要求"空闲农民"，而真实对局里农民永远在采矿；同样的坑当初为"建造兵营"修过一次，补给与科技两支被漏下。测试之所以全绿，是因为 `test_macro.py` 的每个 fixture 造的工人都**没有 orders**（即永远空闲）——**断言的是一个不存在的世界**。修复后真机复测：补给站 0→2、人口 13/13→25/29、农民 13→20。

## 曾经的偏差（全部已关闭，保留记录以便追溯）

> 这一节曾有 8 条非阻断偏差。截至本轮全部关闭——**其中三条在关闭时发现原描述本身是错的**（M9 的集群叠层不是"没做"而是被 `UnitFilter` 缺归属维度挡住；热重载不是"全部重置"而是保留了一半、真正缺的是 `live_editable` 从没被读取；`Sc2GamePort` 不是"待替换的桩"而是接口）。把它们记在这里，因为**一条描述错误的待办比一条没做的待办更危险**：它会让人按错误的前提去规划。

1. ~~**M9 前端完整度**~~ **已全部关闭**：地图图层开关（菌毯/视野/能量场/扩建挂点/区域/矿区/出生点/战术线/未来建筑/单位集群）、生产泳道、含攻击者归因的事件面板、Flow 退出原因，以及**Flow 分支图**（每个 step 连同其出边，高亮当前步与上次实际走的那条边）均已落地。前端纯逻辑断言 27 组 + `node --check` 语法门禁。
2. ~~**M7 LLM 真实路由**：代码就绪，但需要真实 API Key 验证。~~ **已验证并关闭**：用真实 Key 打通 OpenAI 兼容端点（`https://api.deepseek.com`，模型 `deepseek-v4-pro`）实测——
   - `llm_smoke.py --force-llm "把 min_marines 改成 8"` → LLM 返回合法结构化 patch `{'op': 'set_param', 'instance_id': 'main', 'path': 'min_marines', 'value': 8}`；
   - 生产路径 `IntentRouter.route`：`前压` 命中本地技能库 → `attach_strategy bio_push`（设计如此，命令层本地优先）；策略咨询类消息真实走 LLM 并返回可用建议。
   - **顺带抓到一个缺陷并已修**：`_llm_chat_reply` / `_llm_select_skill` 的 `except Exception` 会**静默**退回本地罐头回复——验证过程中一次偶发 API 失败正是这样表现的，玩家无法区分"模型挂了"和"它没话说"。项目红线是"降级运行**并告警**"，因此两处补上 `logger.warning`，并由 `tests/agent/test_router_llm_failure.py` 的 3 组断言钉住（LLM 挂掉时仍答得出话 + 必须留下 warning）。
3. ~~**E2E 真机命令验证**：没有断言"单位确实移动/攻击"。~~ **已修复（004 阶段 2）**：`e2e_real.py` 断言目标存在、不是 (0,0)、落在 playable_area 内，并要求被点名的己方单位在若干帧内出现匹配 ability 且 order 目标在吸附容差内；`tools/e2e_worker_rush_target.py` 断言 ATTACK 目标≈可见敌人位置；反向验证常驻在 `tests/tools/test_e2e_semantics.py`。
4. ~~**planner 生产模拟精度**~~ **ADR-0036 的缺数据项已全部关闭**：矿物速率 0.9、气矿速率 0.9、幼虫间隔 9.9s、开局幼虫 3、六个 gateway 单位的折跃冷却（23.57 / 22.50 / 35.36 两档）全部真机实测；`protoss/warp_gate` 已入 catalog；`model_gaps()` 对星灵不再报警，但仍由 catalog 推导——新增 gateway 单位会让警告回来。**仍不建模（明确取舍，非缺陷）**：饱和曲线、反应堆/多列并行、时空加速、女王注卵。
5. ~~**热重载语义**：live patch 会重建所有 Strategy，状态会重置~~ **已关闭，且原描述比实情悲观**：`reload_strategy` 一直会在 strategy_id 不变时保留 active step、计数器与变量，只有策略真的换了才整体重挂。真正缺的是另一半——`ParamSpec.live_editable` **声明了却从没有人读**（与当初的 `provide_power` / `cluster_centers` 同族），于是「把 min_marines 从 12 调到 8」和「把目标区域改到敌方主基地」在重载时被同等对待：前者不该重置，后者继续沿用旧的步骤进度等于**用新计划从旧计划的中途接着跑**。现编译器把 hot 参数集写进 IR，`_structural_param_changes()` 据此判定，结构性改动会重置该实例并写出 `strategy_reset_structural` 事件（静默重置看起来像策略自己重启了）。断言在 `tests/runtime/test_hot_reload_params.py`（7 条，含「旧 IR 没有 hot_params 时退回保守行为」）。
6. ~~**`Sc2GamePort` 基类**仍是 M0 stub~~ **已关闭**：M8 早已交付，基类不是待替换的桩而是**端口接口**——原来的描述让一个已完成的设计看起来没完成。现改为 `ABC` + `@abstractmethod`，缺方法的子类在**构造时**就失败，而不是在真实对局中途抛 `NotImplementedError`。断言在 `tests/driver/test_game_port_contract.py`。
7. ~~**事件类原子无数据源**：`engaged` / `under_attack` / `event_occurred` / `user_cancel` 在 live 下恒 False。~~ **已修复（ADR-0033）**：runtime 对相邻帧差分产生 `took_damage` / `unit_lost` / `order_completed` / `engaged` / `engagement_started`，`engaged` / `under_attack` 改为**按槽位**作用域，`user_cancel` 由用户取消/接管注入，新增 `clear_event` 动作消费策略级事件。真机场景 `tools/e2e_events_real.py` 已验证三类事件在真实对局中触发并抵达运行中的策略。遗留边界（ADR-0035 后）：归因、精确伤害量与敌方死亡已由 driver 事件流补上（`unit_died` / `unit_took_damage`(+`attacker_type_ref`) / `enemy_entered_vision`，新原子 `damaged_by`），因此"无归因"与"不判定敌方死亡"两项已关闭；**新的边界是**：归因为启发式近似（飞弹/溅射/DoT 当帧找不到指向目标的敌方命令时 `attacker_type_ref` 为空）、看不见的击杀仍不可知、同帧只报一次、`unit_damage_sources` 只有 3 秒窗口（见 ADR-0035 §边界）。
8. ~~**`/api/game/*` 未接线**、`stop()` 为文档化 no-op（ADR-0032）。~~ **已修复（ADR-0034）**：`--service` 常驻模式已实现——父进程 FastAPI + `LiveGameService`，子进程跑完整 `LivePipeline`，快照经队列回传、命令经队列下发并由游戏线程串行执行（请求/响应），`stop_game()` 终止子进程真正结束对局，支持换图换种族。并发边界仍是单进程模式下的一把粗粒度可重入锁；service 模式天然采用 ADR-0031 的二期命令队列方案。

## 004 修复方案已关闭的阻断项

| 问题 | 修复 |
|---|---|
| `tests/` 与 CI 被删，门禁失效 | 阶段 0：revert 恢复，实测基线 266 passed，CI 与本地门禁对齐（ADR-0030） |
| `_build_context` 未接线 → 目标恒为 (0,0) | 阶段 1a：接线 `enemy_unit_positions` / `tactical` / `catalog`；`region_center`/`enemy_center` 无数据返回 None；目标为 None 不生成 Intent |
| `has_ready_base` 等价于"存在任何建筑" | 阶段 1a：改为己方 + catalog `town_hall` role + `progress >= 1.0` |
| live 无地图区域，region 原子全是死数据 | 阶段 1b：复用 `planning.regions_from_geometry` → `MapModel` → `SpatialIndex` 接入 |
| worker_rush 开局无视野时目标为 (0,0) | 阶段 1b：新增 `coalesce` 原子，目标改为"可见敌人质心，否则敌方出生点" |
| `hold_ramp` 把参数名当区域 id、`ParamSpec.default` 从不生效 | 阶段 1b：两处均修，编译期用声明默认值填充 `ir.params` |
| 冒烟 E2E 测不出语义错误 | 阶段 2：结构化 order 目标 + `IntentVerifier` + worker_rush 目标场景 |
| "合法但无数据"的策略无人拦 | 阶段 3：spec-003 §4.5 原子数据依赖表 + `ATOM_DATA_DEPS` + 契约测试 |
| 声明了却永不触发的死边（`UNITS_LOST`） | 阶段 3：编译期强制"每条边必须有分支产生 + 每个 step 从初始步可达"，并按策略描述补上撤退触发条件 |
| 两处硬编码 `TerranMechanics()` | 阶段 5：`get_mechanics(race)` + `GenericRaceMechanics` |
| 密钥全量回传、shutdown 无确认、主链路 print | 阶段 5：掩码 + `confirm: true` + module logger |
| 发行包含 `.git`/缓存/tests | 阶段 5：递归排除 + 产物自校验（旧包实测含 `.git` 174 项、`.mypy_cache` 533 项、`tests` 91 项） |
| live 下区域全部构建失败（真机才暴露） | 真机验收：SC2 的 `start_locations` 只含**敌方**出生点，己方在 `player_start_location`；原实现要求 ≥2 个出生点，1v1 图上永远不满足 → `regions=0`。driver 补充 `player_start_location`，区域推导改为"己方 + 敌方分离"，离线 fixture 全部改成真机形状 |

## 建议

主链路语义与门禁已收口。005 的 U 组 12 条与 P 组 5 条、ADR-0036 的全部缺数据项、M7 与 M9 均已关闭，真机 C1 覆盖当前 HEAD。

下面三条曾经列在这里，现已全部完成，保留记录以便追溯：

1. ~~**planner 精度**：P/Z 特殊机制建模~~ **已完成**：虫族幼虫经济 + 星灵折跃冷却（六个 gateway 单位全部真机实测），ADR-0036 的数据表已清空。
2. ~~**把事件类原子用进内置策略**~~ **已完成（005 step 7）**：`bio_push` / `hold_ramp` 现在消费 `under_attack` / `damaged_by` / `unit_lost`，由 `tests/flow/test_builtin_event_reactions.py` 钉住（该文件同时守着"读未声明参数的分支会静默永不命中"这个失败模式）。
3. ~~**前端剩余缺口**~~ **已完成**：未来建筑落点、单位集群、Flow 分支图三个叠层均已落地，M9 关闭。
