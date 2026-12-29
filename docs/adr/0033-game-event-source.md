---
status: 已实现
date: 2026-08-21
---

# ADR-0033：游戏事件来源——runtime 状态差分（V1），driver 事件流留二期

- 状态：已实现
- 日期：事件源接线迭代
- 相关：spec-003 §4.1/§4.5、ADR-0009（观察新鲜度）、ADR-0026（driver 步进契约）、ADR-0006 §7（用户接管）

## 背景

spec-003 从一开始就声明了四个事件类原子：`engaged`、`under_attack`、`event_occurred(unit_lost|engagement_started|order_completed)`、`user_cancel`。但 live 主链路从未供给 `EvaluationContext.events`，它们**恒为 False**（004 修复方案阶段 3 把这条降级写进了 spec-003 §4.5 的依赖表，并用测试禁止内置策略依赖它们）。

后果是策略作者拿不到"打起来了 / 挨打了 / 死人了"这类最基本的战斗事实，只能用 `enemy_count_near` 这种位置近似去猜。而 `GamePort.events(cursor)` 虽然在接口里，实现却直接 `return []` —— 又是一个"声明了但没数据"。

## 决定

**V1 的权威事件来源是 runtime 对相邻两帧 `GameState` 的差分**，实现在 `runtime/event_source.py`。

理由：

1. **己方单位永远完全可见**，所以"掉血 / 死亡 / 命令结束"这三件事全部可由差分观察到，不需要额外的游戏回调；
2. **确定性且可离线验证**：同一段状态序列产生同一串事件，fixture 和回放都能跑，符合 ADR-0009"一切都带 seq / game_time"；
3. **driver 保持哑**（ADR-0026）：不新增 driver → pipeline 的事件通道，不引入 burnysc2 回调的时序不确定性。

`GamePort.events(cursor)` **在 V1 明确不实现**，docstring 说明原因，不假装返回空列表就等于"没有事件"。burnysc2 的 `on_unit_took_damage` / `on_unit_destroyed` 能提供更精确的归因（谁打的谁），那是二期的事。

### 事件定义（权威表在 spec-003 §4.1/§4.5，此处给判定规则）

单位级事件（针对 `owner == 0` 的己方单位）：

| 事件 | 判定 | 说明 |
|---|---|---|
| `took_damage` | 本帧 hp < 上帧 hp | 只看己方；护盾/血量统一按 `hp` |
| `unit_lost` | 上帧在、本帧不在 | 己方单位不会因失去视野而消失，所以等价于死亡/被消耗 |
| `order_completed` | 上帧有非自动命令、本帧无命令 | 自动命令（采矿等）不计，避免采矿循环刷事件 |
| `engaged` | 有敌对单位在 `engage_radius`（默认 10.0）内，**或**该单位近期挨打，**或**该单位正在执行 ATTACK 命令 | 三者取或；纯位置判定会漏掉"隔着雾打" |
| `engagement_started` | 上帧未 engaged、本帧 engaged | 状态跃变，不是持续状态 |

**时间窗**：`took_damage` 与 `engaged` 是"近期"事实，带 `recent_window`（默认 3.0 游戏秒）的粘滞窗口——一次掉血在之后 3 秒内仍然算"挨打中"，否则单帧的瞬时值几乎无法用于分支判断。`unit_lost` / `order_completed` / `engagement_started` 是跃变，只在发生的那一帧进入帧事件集。

### 两个作用域，不要混淆

- **单位级**（`ctx.unit_events`）：`engaged(slot)` / `under_attack(slot)` 按**槽位**回答——取该槽位当前成员的事件并集。修复前这两个原子**接收 slot 参数却完全忽略它**，任何一个单位挨打会让所有槽位都为真。
- **策略级**（`ctx.events`）：`event_occurred(name)` / `user_cancel` 问的是"本 Strategy 生命周期内是否发生过"，因此帧事件会**累积**到 `StrategyRuntimeState.observed_events`，在 strategy 附加/重载时清空。

累积语义有个明显的脚坑：一旦发生就永远为真。为此新增动作原子 **`clear_event(name)`**，让分支可以"消费"事件（`event_occurred("unit_lost")` → 处理 → `clear_event("unit_lost")`），否则作者只能靠 step 跃变绕开。

### `user_cancel` 的来源

它不是游戏事件，而是**用户意图**，由 `LivePipeline` 注入：

1. 用户显式取消（`cancel_production`，以及 reason 为用户的 `stop`/`cancel` 直接命令）；
2. 用户**接管**了某个已被绑定编组租用的单位（ADR-0006 §7 的接管检测）——这就是"用户显式介入"。

注入走 `FlowRuntimeExecutor.signal_event(name, instance_id=None)`，落在策略级集合里。

## 边界

- 差分看不到**归因**：只知道"我方单位掉了 15 点血"，不知道是谁打的、被什么打的。需要归因（例如"被空军攻击"）时必须走二期的 driver 事件流。
- 差分看不到**同帧内的多次事件**：一帧内掉两次血只报一次 `took_damage`。步进间隔（默认 `step_delay=0.04`）下这不影响分支判断。
- 敌方单位的 `unit_lost` **不判定**：敌方消失既可能是死亡也可能是失去视野，两者不可区分，因此只对己方单位判定死亡。
- `engaged` 的 `engage_radius` 是**近似**：它不读单位射程（射程在 catalog 里但因单位而异，且有升级/地形影响）。写死一个半径是明确的近似，不是遗漏。

## 反例

- ❌ 让 `engaged(slot)` 忽略 slot，用全局"有人挨打"回答。
- ❌ 单帧瞬时值不带窗口：分支几乎永远抓不到那一帧。
- ❌ 用敌方单位消失判定"我打死了敌人"（失去视野同样会消失）。
- ❌ `GamePort.events()` 返回 `[]` 并让上层以为"没有事件发生"。
- ❌ 事件累积却不给消费手段（`clear_event`），逼作者用 step 跃变当开关。

## 验收标准

1. `tests/runtime/test_event_source.py` 覆盖五种事件的判定与窗口过期；
2. `tests/flow/test_atom_data_deps.py` 中 `UNSUPPLIED_LIVE_FIELDS` 为空 —— 依赖契约测试因此**强制** live 真的供给 `events` / `unit_events`，删掉接线即变红；
3. 槽位隔离有专门用例：A 槽位挨打不得让 B 槽位的 `under_attack` 为真；
4. 真机场景 `tools/e2e_events_real.py`：debug 生成敌人打我方单位，断言真实对局里 `under_attack` / `engaged` / `engagement_started` 确实触发。
