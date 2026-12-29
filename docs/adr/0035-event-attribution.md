---
status: 已实现
date: 2026-08-21
---

# ADR-0035：事件归因——driver 事件流补上差分的三个盲区

- 状态：已实现
- 日期：事件归因迭代
- 相关：ADR-0033（V1 事件源）、ADR-0026（driver 步进契约）、spec-003 §4.1/§4.5

## 背景

ADR-0033 的 runtime 状态差分有三个明确的盲区：

1. **敌方死亡不可见**：敌方单位从 `units` 里消失，既可能是死也可能是失去视野；
2. **伤害量不精确**：差分只能看到"两帧之间 hp 掉了多少"，两帧内的多次伤害会被合并；
3. **没有归因**：只知道我方单位挨了打，不知道被谁打。

burnysc2 恰好提供了这些：`on_unit_destroyed`（敌我任意单位死亡、带 tag）、`on_unit_took_damage`（我方受击、带精确伤害量）、`on_enemy_unit_entered_vision`（敌方进入视野）。本 ADR 把它们接成 driver 事件流。

## 决定

### driver 端：缓冲 + 游标

- `RealSc2GamePort` 维护一个有界缓冲（默认 500 条）的 `GameEvent` 队列，每条带单调递增的 `event_id`；
- `events(cursor)` 实现为"返回 `event_id > cursor` 的事件"（游戏模块的 `GameEvent` 类型从 ADR-0002 起就是这么设计的）；
- `consume_events()` 让 pipeline 每帧排空缓冲，喂给 `EventTracker`——**不需要新的跨线程通道**，回调与 `on_step` 在同一事件循环，帧边界排空即可。

### 三种事件

| 事件 kind | 触发 | payload | 填补哪个盲区 |
|---|---|---|---|
| `unit_died` | `on_unit_destroyed(tag)` | `unit_ref`、`owner`（依据死亡时 tag 是否在己方/敌方列表判断）、`type_ref` | 敌方死亡可判定 |
| `unit_took_damage` | `on_unit_took_damage(unit, amount)` | `unit_ref`、`amount`（精确值）、`attacker_type_ref` | 精确伤害量 + 归因 |
| `enemy_entered_vision` | `on_enemy_unit_entered_vision(unit)` | `unit_ref`、`type_ref` | 敌方出现的事实，不靠位置猜测 |

### 归因的判定规则（明确为近似）

`on_unit_took_damage` **不提供攻击者**（burnysc2 的文档明确说这是 TODO）。V1 的归因规则是两步启发式：

1. 受击当帧，在 `bot.enemy_units` 里找**命令目标正好是受击单位 tag** 的敌方单位；
2. 找不到时，取**距离受击单位最近、且在 8.0 范围内**的敌方单位（近战单位就站在目标身上；飞弹命中瞬间 target 可能已清掉）。

两步都找不到时 `attacker_type_ref = None`，事件照样记录——"不知道谁打的"和"没人打"是两回事，不能用后者冒充前者。真机首测证明第一步在 zergling 攻击时**不总能命中**（伤害回调帧里命令目标已清空），第二步是必要回退。

### runtime 端：并入现有快照

- `EventTracker.observe(state, driver_events=None)`：
  - `unit_took_damage` → 设置粘滞窗口（同 ADR-0033），并把攻击者类型写入 `unit_damage_sources[unit_ref]`（同样受窗口约束，窗口过期即忘掉）；
  - `unit_died` → 帧事件 `unit_lost`（owner==0）或 `enemy_lost`（owner!=0）。**敌方死亡事件只从 driver 来**，差分路径仍然不猜；
  - `enemy_entered_vision` → 帧事件 `enemy_entered_vision`（新）。
- 新原子 **`damaged_by(type_ref)`**：按槽位回答"该槽位任一成员在近期窗口内被指定类型打过"，是归因的最终消费面。
- `enemy_lost` / `enemy_entered_vision` 进入 `event_occurred` 允许的事件名集合。

### 回退语义

没有 driver 事件流（离线 fixture、旧调用方）时，一切行为与 ADR-0033 相同：差分继续提供 `took_damage` / `engaged`，只是没有攻击者、敌方死亡不可判定。所以本 ADR 是**纯增强**，不破坏任何既有测试。

## 边界

- 归因是启发式：飞弹/溅射/DoT 都可能让当帧 `enemy_units` 里找不到指向目标的命令，此时 `attacker_type_ref` 为空。需要真归因得等 burnysc2 提供攻击者字段。
- `on_unit_destroyed` 对敌方只在**死亡时可见**才触发（burnysc2 文档原话）——看不见的击杀仍然不知道。
- `damaged_by` 依赖 `unit_damage_sources`，该字段同样带 3 秒窗口；想要"整局谁打过我"的持久事实，用 `event_occurred` 加策略级事件，不在本 ADR 范围内。

## 反例

- ❌ 用"没有攻击者信息"返回"没有受击"。
- ❌ 用敌方从 units 消失冒充敌方死亡（失去视野与死亡不可分，ADR-0033 已禁止）。
- ❌ 为了归因引入 driver → pipeline 的独立线程通道（回调已经在游戏线程上）。

## 验收标准

1. `tests/driver/test_event_stream.py`：用假 bot 触发回调，断言事件缓冲、游标、归因规则（有 target/无 target）；
2. `tests/runtime/test_event_source.py` 增补：driver 事件并入快照、攻击者写入 `unit_damage_sources`、窗口过期、无 driver 事件时回退不变；
3. `tests/flow/test_event_atoms.py` 增补：`damaged_by` 按槽位 + 窗口语义；
4. 真机：事件场景在真实对局里看到 `attacker_type_ref`（debug 生成的 zergling 攻击我方工人）。
