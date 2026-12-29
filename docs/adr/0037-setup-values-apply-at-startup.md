---
status: 已实现
date: 2026-08-31
---

# ADR-0037：设置页保存值在启动时生效，命令行参数优先

- 状态：已实现
- 日期：005 收口后的 U3 产品决策
- 相关：ADR-0010（会话生命周期）、ADR-0034（service 模式的换图/换种族）、`docs/plan/005-可用性收口方案.md` U3

## 背景

`/setup` 保存 7 项配置，但 `run.py` 只用其中 4 项启动（`sc2_path` / `race` / `group_type_ref` / `overlay`），另外三项——`strategy_ref` / `macro_enabled` / `game_seconds`——被静默丢弃。

005 U3 把这条记为 P1，原因不是"少了个功能"，而是**同一张表单里的字段行为不一致**：玩家选了种族会生效，选了策略却不生效，页面对此一字未提。当时采取的保守做法是在页面上写清边界（`4115c67`），把决定权留给真人。

保守做法能消除"静默"，但消除不了"不一致"。本 ADR 做出相反的决定。

## 决定

**三项保存值在启动时生效；显式传入的命令行参数优先。**

合并规则集中在 `core/user_config.py::resolve_startup_settings`，是个纯函数，`run.py` 只负责把 `argparse` 的结果喂进去：

| 字段 | 规则 |
|---|---|
| `race` / `group_type_ref` / `macro_interval` | 命令行传了就用，否则用保存值（**行为不变**） |
| `strategy_ref` | 命令行优先；空字符串（表单第一项"不自动执行"）归一化为 `None` |
| `macro_enabled` | `--no-macro` > `--macro` > 保存值。**关比开优先**，脚本永远能强制关掉 |
| `game_seconds` | 命令行优先；保存值 **≤ 0 视为不限时** |
| `overlay` | 任一侧要求即打开（行为不变） |

## `game_seconds` 为什么必须改哨兵值

这是本 ADR 里唯一有真实危险的字段，单独说明。

改动前：`setup.js` 存的是 `Number(input.value) || 120`，而输入框 HTML 里硬编码 `value="120"`。也就是说——**任何人只要点过一次"保存"，config.json 里就有 `game_seconds: 120`**，哪怕他从没想过限时。

在旧行为下这无害，因为 `run.py` 根本不读它。一旦保存值开始生效，它就变成一颗地雷：玩家打正常对局，**第 120 秒游戏被强制结束**，而他完全不知道是自己某次点保存造成的。这类"贴心地替用户做主"恰恰是本项目红线"配置错误可以降级运行并告警，但不能打崩游戏"要防的东西。

因此同时改三处，缺一不可：

1. `UserConfig.game_seconds` 默认值 `120` → `0`，`0` 表示**不限时**；
2. `setup.js` 留空存 `0`，**删掉 `|| 120` 兜底**；读回时 `0` 显示为空；
3. `setup.html` 输入框去掉 `value="120"`，改 placeholder"留空 = 不限时"。

`api/app.py` 的 `SetupConfigRequest.game_seconds` 默认值同步为 `0`，否则一个不带该字段的 POST 会重新种下 120。

断言钉在 `tests/core/test_startup_settings.py::test_zero_is_the_default_so_saving_the_form_cannot_impose_a_time_limit` 与 `tests/frontend/test_setup_page_promises.py`（后者直接断言页面里不再出现 `value="120"` 和任何 `|| 120` 兜底）。

### 迁移边界（诚实记录）

改动前保存过设置的本地 `config.json` 里带着 `game_seconds: 120`。新语义下它会被当作"玩家要求限时 120 秒"——**无法与"表单默认值恰好被存下来"区分**，因为旧数据没有留下区分二者的信息。

判断：`config.json` 在 `.gitignore` 里、不随发行包分发、v0.1.0 尚未发布，受影响的只有开发机上的本地文件；删掉 `config.json` 或在设置页把秒数清空即可。不为此引入版本号字段——为一个未发布版本的假想用户增加持久化结构，成本高于收益。

## 为什么不选另一条路

另一条路是"保持不生效，只在页面标注"。它更安全，但要求玩家理解一个奇怪的规则：这张表单里有些字段是配置、有些只是备忘。表单不该有两种字段。

而且"标注"版本的边界会持续腐烂——每加一个设置项都要重新判断它属于哪一类，且判断结果只写在 HTML 注释里。集中到一个有断言覆盖的纯函数里，比散落在页面文案里更难写错。

## 后果

- 玩家在 `/setup` 选"工人冲锋"并保存，下次 `python main.py play` 就会执行工人冲锋；不想要就选回"不自动执行"，或用 `--strategy-ref` 覆盖。
- `--no-macro` 成为有意义的开关（此前保存值恒为关，它无事可做）。
- `_run_service_mode` 一并改用合并后的 `overlay`：此前它读的是 `args.overlay`，保存的 `overlay=true` 在 service 模式下不生效——同一类 bug 的最后一处。
- 合并逻辑有 13 组断言覆盖，`run.py` 里不再有"读哪个值"的分支。
