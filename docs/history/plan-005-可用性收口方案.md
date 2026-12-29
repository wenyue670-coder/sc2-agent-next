> **历史快照**（2026-10-18 移入 `docs/history/`）：内容反映当时状态，勿作为现状引用。
> 现状见 [STATUS.md](../STATUS.md)，架构见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

# 005 可用性收口方案（前后端"真正能用"）

- 状态：**已实施**（离线部分全部完成；真机验证与两项产品决策待真人，见文末"仍需真人参与"）
- 依据：004 修复方案（P1 闸门常驻 / P2 语义优先 / P3 文档同源）已关闭主链路的**正确性**问题；本方案处理它没覆盖的**可用性**问题——功能确实实现了，但玩家用起来看不出成功失败、看到的数字不可信、或前后端承诺不一致
- 适用范围：`browser/static` 全部页面、`api/app.py`、`core/live_pipeline.py`、`core/game_service.py`、`run.py`、`planner/projection.py`、`mechanics/`
- 红线（与 004 一致）：不放松断言；每条独立提交并附验收证据；文档与代码同步；**不模拟战斗结果**；离线 fixture 必须镜像真机数据形状

---

## 第一部分：一句话结论

主链路"动得对"已经由 004 锁住，但**玩家看到的那一层还不可信**：指令被游戏拒绝时界面照样报成功、没有对局时界面显示 500 晶体矿并亮"在线"、生产页那条投影曲线在数学上不可能为真（模拟里根本没有采集收入）。本方案把"可信度"当成功能来修。

分两组：

- **U 组（可用性/契约，12 条）**：前端与 API 之间"后端算了但前端不看""前端看了但后端不产生""失败被吞成成功"的缺口；
- **P 组（投影可信度，4 条）**：`planner.simulate` 的基础模型缺陷。**这四条是 P/Z 特殊机制建模的前置条件**——在没有收入、忽略训练时长、不校验补给、`mechanics` 还是死参数的模型上加幼虫和折跃，只会做出更精致的错误答案。

证据标注：`[实测]` = 本轮实际跑出来的数字；`[已核对]` = 我逐行看过源码确认；`[待核对]` = 有 `文件:行号` 证据但实施时需再确认一遍。

---

## 第二部分：U 组——可用性与契约缺口

### U1 [P0][已核对] 指令"下发成功但游戏拒绝执行"对玩家完全不可见

- 现象：后端为这件事专门建了一条可观测通道——`driver/real_game_port.py:638,670`（`last_apply_errors`，带上限裁剪）→ `core/live_pipeline.py:909-913`（`apply_errors_provider`）→ `run.py:287` 注入 → `api/app.py:455-458`（`/api/health` 返回最近 5 条 `apply_errors`）。全仓 43 处引用，连测试都有（`tests/runtime/test_live_pipeline_hygiene.py:188-203`）。但前端唯一读 `/api/health` 的地方只取 `health.status`（`browser/static/app.js:159-160`），整个 `browser/static` 对 `apply_errors` 零引用。
- 影响：玩家点地图下令 → 界面 toast"已命令 N 个单位" → SC2 因目标非法/单位已死/动作 `pending` 拒绝执行 → 玩家什么都看不到，只能得出"这功能是坏的"。`README.md:35` 和 `SCOPE.md:12` 都把"未生效记入 last_apply_errors"当成已交付能力，实际上玩家看不到。
- 修法：轮询里并行拉 `/api/health`，把 `apply_errors` 最近条目渲染进事件面板/命令结果区并给一次警示 toast（同一条错误不重复弹）。
- 验收：`/api/health` 返回非空 `apply_errors` 时页面 DOM 必须出现对应文案——写成前端渲染函数的纯单测（Node 侧或用 `tools/ui_human_sim.py` 断言）。

### U2 [P0][已核对] 没有真实对局时展示未标注的假数据，且"在线"徽章与"离线"指引同屏矛盾

- 现象：`api/app.py:288` 与 `:319` 在无 live provider 时返回 `source:"fake"` 的 500 晶体矿 / 100 瓦斯假状态与假投影，`:729-734` 假历史曲线。前端 `state.js:68-74` 直接渲染这些数字，全前端对 `source` / `fake` 零判断；`refresh()` 只要请求成功就 `setStatus(true)` 置"在线"（`state.js:562`），而 `updateGuidance` 又因 `state.running===false` 显示"离线"指引（`state.js:444-447`）。
- 影响：按 `README.md:162` 用 `uvicorn api.app:app` 只开 UI 的玩家、以及游戏还没出第一帧或启动失败的玩家，会看到"500 晶体矿 + 绿色在线 + 离线指引"三者同屏，无法判断到底连上了没有。
- 修法：`source==="fake"` 时在资源区加"演示数据"徽标并把连接徽章按 `running` 判定；`run.py` 启动失败的 error 要能被 `/api/state` 读到，而不是只 `print` 到控制台。
- 验收：断言 `source==="fake"` → 页面出现"演示数据"且徽章不为"在线"；断言启动失败后 `/api/state` 不再返回纯 fake 成功态。

### U3 [P1][已关闭：ADR-0037] 设置页的"策略/自动运营/游戏秒数"保存后被启动逻辑静默忽略

> 后续进展：本轮的保守做法（只标注不生效）已被 **ADR-0037** 取代——三项保存值现在启动时生效，命令行参数优先，`game_seconds` 以 `0` 表示不限时。下面保留本轮的原始记录。

- 现象：`setup.html:53-74` 提供这三项，`setup.js:12-25` 保存，`/api/setup/status` 也回读；但 `run.py:230,238,239` 一律只用命令行参数，只有 race / group_type_ref / overlay 会读已保存值（`run.py:236-237` 的注释承认"不自动从 saved 启动"，但设置页没写）。
- 影响：玩家在设置页选了"工人冲锋"、勾了"自动运营"、填了 120 秒，进游戏全部不生效——而同一页的种族却生效了，这种不一致比全都不生效更让人困惑。
- 修法：二选一并写进文档：让 `run.py` 读这三项已保存值，或在设置页明确标注"仅命令行参数生效，或进驾驶舱手动开启"。
- 验收：若选"生效"，断言保存 `strategy_ref=worker_rush` 后构造出的 `LivePipelineConfig.strategy_ref` 非空；若选"标注"，断言设置页存在该提示文本。

### U4 [P1][已核对] `--service` 模式只有"开始"，没有状态、没有停止、失败无反馈、网页换不了种族

- 现象：后端闭环是完整的——`api/app.py:805-833` 的 `/api/game/status|start|stop`，子进程 `finished` / `error` 会上报（`core/game_service.py:290-299,410-413`）。前端只有 `planning.js:154` 一处 `/api/game/start`，且请求体只带 `map_name` + `game_seconds`；全前端对 `/api/game/status`、`/api/game/stop` 零引用。
- 影响：`README.md:22,38,102,146` 承诺"网页远程开局 / 换图 / 换种族 / 中途停止"，实际网页只能开局：开完看不到 running/frames、子进程因图名错误或 SC2 崩溃而失败时玩家只见到"地图启动中"的成功 toast，想停要自己 curl。这是"文档承诺 > 实现"的典型。
- 修法：规划页补状态条（轮询 `/api/game/status`）+"停止对局"按钮（`/api/game/stop`），start 表单补 race / strategy_ref；`finished && error` 要渲染成错误。
- 验收：断言前端存在 `/api/game/stop` 与 `/api/game/status` 调用路径；断言 `status.error` 非空时页面出现错误文案。

### U5 [P1][已核对] 规划"应用"忽略 `ok`，0 条建议也报"应用完成"

- 现象：`planning.js:123-145` 只统计 `result.applied`，从不看 `result.ok`；`applied` 为空时走 else 分支显示"应用完成，已执行 0 条建议"并弹成功 toast（`:137-138`）。后端 `api/app.py:641` 恒返回 `ok:True`。
- 影响：玩家点"应用规划"，界面说完成，实际一条没执行。
- 修法：先判 `result.ok`，再判 `applied.length===0` → 显示"没有可应用的建议"，不弹成功 toast。
- 验收：断言 `applied=[]` 时页面不出现"应用完成"。

### U6 [P1][已核对] 校验失败详情永远到不了玩家眼前（分支不可达）

- 现象：`/api/command` 走 flow_patch 时把详情放 `result.edit.errors` 并令 `result.ok=edit.ok`（`api/app.py:395-398`）。前端 `state.js:504-510` 的 `summarize` 先 `if (result.ok === false) return result.error || "操作失败"`——此时 `result.error` 是空的，于是恒返回"操作失败"，紧随其后的 `result.edit.ok===false` 分支（本来会展示 `errors` 详情）**永远不可达**。
- 影响：自然语言切换策略失败时玩家只看到"操作失败"，后端已经准备好的具体校验原因被吞掉，玩家无法自救。
- 修法：把 `edit.ok===false` 的判断提到 `ok===false` 之前。
- 验收：`summarize({ok:false, edit:{ok:false, errors:["x"]}})` 必须返回含 `x` 的文案——纯函数单测。

### U7 [P1][待核对] 战斗事件与攻击者归因直接把英文枚举和裸 `type_ref` 摆给中文玩家

- 现象：事件名是英文常量（`runtime/event_source.py:42-52`：`took_damage` / `unit_lost` / `enemy_lost` / `enemy_entered_vision` / `engaged` / `engagement_started`），`state.js:410-431` 原样渲染成 chip；归因渲染成 `← terran/marine`（`state.js:423-425`），HUD 同样（`hud.js:40-41`）。
- 影响：ADR-0035 做出来的归因，玩家看到的是内部标识符。
- 修法：加事件名 → 中文、`type_ref` → catalog 中文名（`display_name_zh` / `aliases_zh` 已在 catalog 里）两个映射，只在渲染层做，不动事件常量本身。
- 验收：断言渲染结果不含裸英文事件常量与裸 `type_ref`。

### U8 [P1][待核对] 自动运营开关失败时复选框不回滚、状态文案反而报"已关闭"

- 现象：`app.js:107-118` 成功分支写 `result.enabled ? "已开启" : "已关闭"`；请求失败时 `result.enabled` 为 undefined → 显示"已关闭"，但复选框仍停在玩家勾上的状态，且无 toast。
- 影响：状态文案与控件自相矛盾。
- 修法：失败回滚 checkbox 并 toast；handler 未配置时直接禁用。
- 验收：断言 `/api/macro` 返回 `ok:false` 时复选框回到原状且出现错误提示。

### U9 [P1][已核对，与初版审计结论不同] "能量场"图层是死控件，但根因是两处契约破裂

初版审计说"驱动只产出 creep/visibility"，只对了一半。真实根因有两条，缺一不可：

1. **能力名不匹配**：`mechanics/base.py:186` 判的是 `if "power" in entry.capabilities`，而 catalog 里 pylon 的能力名是 `provide_power`（`game/catalog/protoss.json`，全仓没有任何条目声明 `power`）→ `LayerComputer` 算出来的 power 层**恒为全 0**，三族都是。
2. **payload 走的是 raw 状态**：`core/live_pipeline.py:291-292` 用 `LayerComputer` 算出 enriched 层，但对外快照是 `raw_state_to_payload(raw)`（`:379`）——**enriched 的 power / addon_attachment 从来没有进过 API**，前端 `index.html:142` 的复选框和 `state.js:354` 的绘制代码永远拿不到数据。

- 影响：勾"能量场"永远没反应；`addon_attachment` 层同样白算。
- 修法：修 (1) 的能力名（以 catalog 为准，改 `LayerComputer`），修 (2) 把 enriched 的派生层并进 payload；两条都改完前端才有数据。若决定不做，就删掉复选框——**不允许留死控件**。
- 验收：单测断言"给一个带 pylon 的建筑列表 → power 层存在非 0 单元"；断言 `/api/state` 的 `map_layers` 含 power 键。

### U10 [P2][已核对] 单进程默认模式下"启动所选地图"是个点了才知道不能用的按钮

- 现象：地图下拉在单进程下也会被 `/api/plan/context` 正常填满（`planning.js:79-95`），按钮无禁用态；点击后后端返回 `live game service not configured (start with --service)`（`api/app.py:813-814`），前端靠字符串匹配 `--service` 才提示要换启动方式（`planning.js:163-170`）。
- 修法：初始化时拉 `/api/game/status`，`service===false` 就预先禁用并写明原因。
- 验收：断言 `service=false` 时按钮初始 `disabled` 且有说明。

### U11 [P2][待核对] 地图指挥只有鼠标一条路

- 现象：只有 `map-canvas` 的 click（`app.js:29-57`），canvas（`index.html:136`）无 `tabindex` / `role` / `aria-label`，全站 CSS 无 `:focus` 规则。
- 修法：canvas 可聚焦 + 可访问名称，或提供"输入坐标下令"的文本替代路径。
- 验收：断言 canvas 可聚焦且有可访问名称。

### U12 [P2][已核对] 投影 warnings 算了但不进 payload

- 现象：`Projection.warnings()`（`planner/projection.py:111-120`，检测补给受阻）已实现，但 `core/live_pipeline.py:463-468` 组的 payload 只有四条曲线，warnings 不在其中，前端也没有消费点。
- 修法：warnings 进 payload，生产页显示"补给受阻"。
- 验收：断言 `/api/projection` 含 `warnings` 且前端渲染它。**注意**：warnings 的价值取决于 P 组修完之后曲线本身是否可信。

---

## 第三部分：P 组——投影可信度（P/Z 建模的前置条件）

实测方法：12 个 SCV + 1 指挥中心 + 1 兵营，500 矿，`train_while_affordable: terran/marine, limit 5`，`horizon=30`，真实 catalog。

### P1 [实测] 投影完全没有采集收入模型：资源只减不增

```text
mineral curve: (0s,500) (1s,450) (2s,400) (3s,350) (4s,300) (5s,250) (6s,250) ... (30s,250)
```

12 个工人跑 30 秒，矿从 500 掉到 250 再也不动。真实 SC2 里 12 工人 30 秒约进 250 矿，也就是说**第 30 秒的误差已经是 500 矿量级**。`simulate` 的循环里没有任何给 `minerals` / `vespene` 加数的语句。

- 影响：驾驶舱生产页那条虚线投影、`when_affordable`、`flow/submission.py` 提交门禁里的 `simulate` 判据，全部建立在"经济只会枯竭"的世界上。这不是"精度较粗"，是方向性错误。
- 修法：确定性收入模型：`矿工数 × 单位时间采集率`，气矿按气矿建筑 × 分配上限。**必须在 ADR 里写明不建模什么**（矿点距离、饱和度、路径、返程、MULE、后期矿枯竭），并把速率作为具名常量而非散落魔数。
- 验收：断言"12 工人 30 秒后矿量 > 起始值"；断言无工人时收入为 0；断言曲线确定性（同输入两次结果逐点相等）。

### P2 [实测] 单位训练时长被完全忽略：catalog 写 18 秒，投影 1 秒就下线

```text
catalog terran/marine build_time = 18
events: (1s train_started) (2s unit_trained) (2s train_started) (3s unit_trained) ...
```

`simulate` 每个模拟秒从每个建筑的 `production.queue` 弹出一个并立刻成兵（`planner/projection.py:220-247`），建筑自己反而是按 `build_time` 累进的（`:200-217`）。于是"5 个陆战队"在投影里 6 秒完成，真机要 90 秒。

- 修法：给生产建筑维护剩余时间（`build_time` 来自 catalog，经 `mechanics.build_time`），到点才产出；一个建筑同时只推进队首。
- 验收：断言"单兵营产 5 个陆战队的完成时刻 ≈ 5×18 秒（±1 步）"；断言完成事件时间单调。

### P3 [实测] 投影不校验补给上限：supply_used 直接穿过 supply_cap

```text
supply_cap = 15;  supply_used curve: 12 → 13 → 14 → 15 → 16 → 17 ...
```

`_try_train`（`:365-418`）只查矿和气，不查补给；而 `GenericRaceMechanics.can_train`（`mechanics/base.py:126-128`）**本来就有**"supply blocked"判据——投影只是没调用它。于是投影会预测出 SC2 根本不会执行的生产，`Projection.warnings()` 里那条"supply blocked"检测也因此变成检测自己造出来的幻觉。

- 修法：训练判据统一走 `mechanics.can_train`；补给在**训练开始**时占用（SC2 语义），不是完成时。
- 验收：断言 `supply_used` 永不超过 `supply_cap`；断言补给卡住时不再产生 `train_started`；断言补给站建成后恢复生产。

### P4 [已核对] `mechanics` 是投影里的死参数——P/Z 建模目前没有承载点

`simulate(initial_state, spec, mechanics, horizon, catalog)` 要求一个 `RaceMechanics`，但函数体从头到尾没有调用它的任何方法：`_build_time_for(type_ref, mechanics, catalog)`（`:306-314`）只读 catalog，`_try_train` / `_try_build` 收下 `mechanics` 后同样不用。004 阶段 5 做的"mechanics 种族化"（`get_mechanics(race)` + `GenericRaceMechanics`）**根本没有到达投影**。

- 影响：这解释了为什么"P/Z 特殊机制未建模"一直挂在 AUDIT 里——不是没写，是**没有地方可写**。`GenericRaceMechanics` 的 docstring 自己就写着"a race only needs its own subclass for rules the catalog cannot express (zerg larva economy, protoss warp-in timings)"，那个子类位置至今是空的。
- 修法：把投影的三个判据（能不能训 / 能不能建 / 要多久）全部改成走 `mechanics`，让 `RaceMechanics` 成为投影唯一的种族知识入口；然后 `ZergMechanics` / `ProtossMechanics` 才有意义。
- 验收：删掉投影里对 `mechanics` 的任一调用必须让某个测试变红（负向验证，写进提交说明）。

### P5 P/Z 特殊机制（在 P1–P4 之上，由 ADR-0036 定边界）

- **虫族**：幼虫经济——孵化场系单位按固定节拍产幼虫、每基地上限、`production_ability: LARVATRAIN_*`（catalog 已有此字段，见 `game/catalog/zerg.json`）的单位消耗幼虫、Zergling 一幼虫两只；建造由 drone 变形（**建筑会吃掉一个工人**，当前投影只加建筑不减工人）。女王注卵**明确不建模**（属操作层，需要能量与玩家节奏）。
- **星灵**：`protoss/warp_gate_research` 已在 catalog 且带 `sc2_name: WARPGATERESEARCH`（`protoss.json:1277-1299`）；折跃门的行为差异是"冷却 + 并行折跃"而不是队列。**这里有个坑**：`driver/sc2_mapping.py:128-132` 的 `_normalize_upgrade` 返回的是 SC2 的 `UpgradeId` 名（`WARPGATERESEARCH`），不是稳定 id `protoss/warp_gate_research`，而同文件 `:97-103` 的 `_sc2_name_to_type_ref` 早就能做这个映射却没被它使用——所以"研究好了没"这个判据现在两边对不上。先修这个纯函数并单测，再谈折跃。时空加速**明确不建模**。
- 红线：catalog 没有的数字**不许凭记忆硬编码**。缺数据时的正确做法是退化为 catalog 时长并在投影里给出具名 warning，同时在 ADR 里记为待补数据项——绝不假装建模了。

---

## 第四部分：执行顺序与提交策略

| 序 | 内容 | 提交粒度 | 依赖 |
|---|---|---|---|
| 1 | U1 + U2（P0：命令失败可见、假数据可辨） | 1–2 个提交 | 无 |
| 2 | U5 + U6 + U8（失败可见性三连） | 1 个提交 | 无 |
| 3 | **ADR-0036** + P1 + P2 + P3 + P4（投影可信度） | ADR 单独提交，代码 1–2 个提交 | 无 |
| 4 | P5 虫族幼虫经济 | 1 个提交 | 3 |
| 5 | P5 星灵折跃（含 `_normalize_upgrade` 纯函数修复） | 1–2 个提交 | 3 |
| 6 | U4 + U10（service 闭环与死按钮） | 1 个提交 | 无 |
| 7 | 事件归因用进内置策略（`under_attack` / `damaged_by` 提前撤退） | 1 个提交 | 无 |
| 8 | U3 + U7（设置一致性、中文化） | 2 个提交 | 无 |
| 9 | U9 + U11 + U12（图层契约、键盘可达、warnings） | 2–3 个提交 | U12 建议在 3 之后 |
| 10 | 收口：离线门禁全绿 + 干净打包 + 文档同步 | 1 个提交 | 全部 |

每个提交都必须：`ruff check` / `ruff format --check` / `mypy` / `pytest` 回归绿，提交说明写清"改前是什么现象、改后靠哪个断言保证不复发"。

---

## 第五部分：需要真人参与的事项（不由本方案自行完成）

1. **真机 E2E**：`e2e` / `e2e-worker-rush` / `e2e-events` 会真的拉起 SC2 窗口，需要 `SC2PATH` 和一张 1v1 天梯图；P 组改完后**必须**重跑这三条并把数字贴回 AUDIT。
2. **权威门禁**：`scripts/verify_clean_env.ps1` 需要正常令牌（受限令牌下 2 个用例会因 owner-only ACL 报 `PermissionError`，另有 2 个 service 模式用例因禁止 multiprocessing 队列而 skip，均已在 `AUDIT.md` 定性）。
3. **LLM 真实 Key**：`AUDIT.md` 里"M7 LLM 真实路由未验证"仍然开着，需要一把真 Key 才能关闭。
4. **U3 的二选一**、**U9 的"修 or 删"**：都是产品口味问题，实施时按"不留死控件、不留静默忽略"的原则先做保守选择，最终由真人确认。

---

## 第六部分：实施结果

- 状态：**U 组 12 条与 P 组 5 条全部实施完毕**（离线可闭环的部分）；真机 E2E 与需要真人拍板的两项列在文末。
- 纪律：每条独立提交，提交说明写"改前什么现象 / 改后靠哪个断言不复发"；每次提交后回归 `ruff check` / `ruff format --check` / `mypy` / `pytest`。

| 提交 | 内容 |
|---|---|
| `docs: close the status drift...` | 前置：AUDIT/SCOPE/release05/README/ADR 索引/共识总览 与实现对齐（本方案之前的欠账） |
| `docs: add the 005 usability closure plan` | 本方案（16 条，带 `文件:行号` 或实测数字） |
| `feat(cockpit): make refused commands and demo data impossible to miss` | U1 指令被拒可见（/api/health 进轮询 + 顶部提示条 + 去重 toast）、U2 假数据标注与"在线"判定统一、启动失败经 `/api/state` 发布 |
| `fix(cockpit): stop reporting failures as successes` | U5 应用 0 条不再算成功、U6 校验详情不再被吞、U8 自动运营开关失败回滚 |
| `fix(planner): make the projection an economy that can be believed` | P1 采集收入、P2 训练时长、P3 补给上限与占用/供给时机、P4 mechanics 成为唯一种族入口（ADR-0036） |
| `feat(mechanics): model the zerg larva economy...` | P5 虫族幼虫经济；星灵折跃改为**具名 model gap**（缺数据不猜）；`_normalize_upgrade` 映射修复 |
| `feat(cockpit): finish the service-mode loop...` | U4 状态/停止/换种族闭环、U10 死按钮消除、U7 事件与归因中文化（新增 `/api/catalog/names`）、U12 投影 warnings 进前端 |
| `fix(cockpit): make the power map layer real...` | U9 两处契约破裂（能力名 `provide_power` / 派生层从未出 pipeline） |
| `feat(flow): let the built-in strategies actually use the combat events` | 事件归因用进 `bio_push` / `hold_ramp`（被打就算接触、真损失才提前撤） |
| `docs(setup): stop silently ignoring three saved settings` | U3 保守做法：页面写清三项在哪生效，不改启动行为 |
| `feat(cockpit): a keyboard path to positional orders...` | U11 坐标下令 + canvas 可聚焦；顺带补上**前端语法门禁** |

### 门禁实测（本机受限环境）

```text
python -m pytest          -> 438 passed, 2 skipped, 1 failed, 1 error   （005 开工时 397 passed）
python -m ruff check .    -> All checks passed
python -m ruff format --check -> 239 files already formatted
python -m mypy .          -> Success: no issues found in 173 source files
```

那 4 项非绿全部是环境造成（受限令牌的 owner-only ACL 2 项、禁止 multiprocessing 队列 2 项 skip），定性见 `AUDIT.md`；**没有为了变绿放松任何断言**。

### 计划之外发现并修掉的问题

新加的闸门与实测立刻抓到了本方案没有列出的缺陷：

1. **投影从不携带 `upgrades`**：初始状态里的升级在 `_SimState.to_game_state()` 就被丢掉，任何"某升级研究完了吗"的判据在投影里恒假——星灵折跃检测正是撞在这上面才暴露。
2. **`_base_type_refs` / `_base_type_for_race` 查不存在的 `base` 角色**（真实是 `town_hall`）：新单位被放在 (0,0)，`expand_when` 永远看不到已有基地。与 U9 的 `provide_power` 是同一类"契约名不匹配"。
3. **`build_when` 每帧重复下单**（一个 placement 只能有一座）：只浪费矿时没人发现，接上虫族"建造吃掉一个 drone"后立刻表现为 12 个工人被吃到 2 个——测试就是这样抓到的。
4. **补给的供给方时机错了**：`_try_build` 在下单当帧就把 `supply_provided` 加进 `supply_cap`，于是"刚开始造的补给站"立刻解除封锁。
5. **前端没有任何语法门禁**：驾驶舱有语法错误也能在 pytest 全绿的情况下发布，只表现为白屏。已补 `tests/frontend/test_frontend_syntax.py`（含"坏语法必须判红"的负向用例）。
6. **只读审计的一处误判被纠正**：能量场图层不是"驱动没产出"，而是能力名不匹配 + 对外快照走 raw 状态两处契约破裂——两者缺一，开关都不会有数据。

### 仍需真人参与（未做，不假装做了）

1. **真机 E2E**：`e2e` / `e2e-worker-rush` / `e2e-events` 会真的拉起 SC2；P 组改动了投影模型、事件改动了内置策略行为，**必须**重跑三条并把数字贴回 `AUDIT.md`。
2. **权威门禁**：`scripts/verify_clean_env.ps1` 需要正常令牌（受限令牌下 2 个用例必然 `PermissionError`）。
3. ~~**U3 的产品决策**：设置页保存的策略/自动运营要不要在启动时生效（本轮只把边界写清楚）。~~ **已拍板（ADR-0037）**：生效，命令行优先；`game_seconds` 改 `0`=不限时的哨兵值以免表单默认值把正常对局掐断。见 `DECISIONS.md` §8.1。
4. **ADR-0036 的待补数据项**：折跃冷却、对局开始时的幼虫数、采集速率的权威值——都需要真机测量或数据导出。
5. **LLM 真实 Key 验证**：`AUDIT.md` 里这条仍开着。

---

## 第七部分：审计清单的两处收尾

### 1. 只读审计的表头数错了一条（已核实，不是传输丢失）

那份审计报告表头写"共 14 条：P0×2 / P1×6 / P2×6"，但正文只枚举了 **13** 条（P0×2 / P1×6 / **P2×5**）。从子代理会话记录里恢复原文逐条数过：不存在第 6 条 P2，是它自己数错了自己的清单。**记在这里，是为了不让"少了一条"变成后人翻账时的悬案。**

### 2. 补一条真的 P2-6（本轮自己审出来的）

### [P2-6] HUD 从不显示"指令被拒"与"启动失败"——U1/U2 只修了驾驶舱

- 现象：U1（`01e8641`）把 `/api/health` 的 `apply_errors` 接进了驾驶舱轮询，U2 把假数据/启动失败接进了驾驶舱徽章与提示条；但 `browser/static/hud.js` 的轮询只拉 `/api/state` 与 `/api/flow`，`#hud-alert` 只用于战斗告警。
- 影响：用 `--overlay` / `python main.py overlay` 的玩家**看的是 HUD 而不是驾驶舱**，对他们来说那两个 P0 根本没修：指令被 SC2 拒绝、或者 SC2 压根没起来，悬浮窗上一个字都不显示。
- 修法：HUD 同样拉 `/api/health`（失败不影响本次轮询），复用已经有断言覆盖的纯函数 `buildAlerts`；战斗告警优先，其余按行接在后面。
- 验收：`buildAlerts` 的断言已覆盖三类内容（演示数据 / 启动失败 / 指令被拒）；`tests/frontend/test_frontend_syntax.py` 保证 HUD 模块可解析。

### 3. LayerComputer 收尾（U9 的剩余部分）

U9 那次只修了"能不能算对 + 能不能送出去"，这次把剩下三件做完：

| 问题 | 修法 |
|---|---|
| 半径 7.0 是循环体里的匿名魔数 | 半径改由 catalog 的 `layers_provided` 提供（水晶塔已声明 `radius: 6.5`），代码里只留一个具名兜底常量 `DEFAULT_POWER_RADIUS`——**改错一个场半径从此是改数据，不是改代码** |
| 能量场是**方的** | 原来用切比雪夫距离（`max(|dx|,|dy|)`），于是外接正方形的四个角也被算作有能量。改成真正的圆 |
| 每标记一个格子就重建整张不可变网格 | `object.__setattr__` 每格一次，一个水晶塔每帧几千次 tuple 重建，而且发生在**整帧锁内**。改成先用可变网格标记、最后一次性冻结 |
| `addon_attachment` 算了但从没送出去 | 与 power 一起发布，并在地图图例加"扩建挂点"开关；同时**全 0 的派生层不再发送**——每秒把 28k 个 0 送到前端去画一片空白，比"这个开关暂时没数据"更糟 |
