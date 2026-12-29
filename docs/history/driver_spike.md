> **历史快照**（2026-10-18 移入 docs/history/）：M0 阶段驱动探针记录，其中旧工程路径已不存在。
> 现状见 [STATUS.md](../STATUS.md)，驱动契约见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

# Driver Spike 记录（M0.5，部分完成）

> 状态：**部分完成**。以下事实均为本机实测；未实测项明确标出，M0.5 尚未达到
> 退出门禁（CommandPolicy 必须覆盖 spec-003 全部 V1 动作，M0.5-2）。
>
> 环境：Python 3.14.4 + burnysc2 7.3.0（模块名 `sc2`）+ StarCraft II
> `C:\Program Files (x86)\StarCraft II`；地图 `Maps\LadderMap\LadderMap.SC2Map`、
> `Maps\TestMicro\TestMicro.SC2Map`。运行方式：

```bash
set SC2PATH=C:\Program Files (x86)\StarCraft II
python tools/driver_spike_basic.py
```

## 1. 已实测并锁定的结论

### 1.1 版本组合（M0.5-6）

- Python 3.14.4 + burnysc2 7.3.0 可创建游戏、步进、读取观察、下发命令并退出。
- `pip list` 中的发行版名是 `burnysc2`，实际 import 模块名是 `sc2`；M8 driver 的
  import 检查应以模块名 `sc2` 为准。

### 1.2 step / on_step 时序（M0.5-1）

实测（`tools/driver_spike_basic.py`，realtime=False）：

| iteration | game_loop | self.time |
|---|---|---|
| on_start | 0 | — |
| 0 | 0 | 0.0 |
| 1 | 4 | 0.17857 |
| 2 | 8 | 0.35714 |
| 7 | 28 | 1.25 |
| 8 | 32 | 1.42857 |

- `on_start` 先执行一次，随后每次迭代 `on_step`；iteration 0 看到的是
  `game_loop = 0` 的观察。
- 每次步进 `game_loop + 4`；`self.time = game_loop / 22.4`（burnysc2 约定）。
- “跨整秒”发生在两次 on_step 之间（0.89s → 1.07s），所以 driver 的
  ObservationPacket 只能在下一帧 on_step 生成，不可能在整秒瞬间生成。
- 框架实际循环顺序（sc2/main.py）：`observation → issue_events → on_step →
  _after_step（提交 self.actions）→ client.step`。因此**on_step N 提交的命令，
  on_step N+1 的观察中可见**；与 ADR-0026“Intent 下一 step 生效”完全一致。
  `_after_step` 在 `client.step` 之前发送 action。
- `on_start` 抛异常会直接判负并退出进程，driver 必须自行兜底，不能靠框架。

### 1.3 坐标与 size 2/3/5 fixture（M0.5-3，ADR-0027）

实测（`tools/driver_spike_placement.py`，LadderMap）：

- `placement_grid` 尺寸 176×160，与 map_size 一致。
- SC2 世界坐标原点在左下（与项目约定一致）；`placement_grid[(x, y)]` 用整数世界
  坐标索引。
- 建筑世界中心公式实测成立：

```text
world_center = (TL + BR) / 2 + 0.5
             = TL + size / 2
br = TL + size - 1
```

| size | TL 实测 | world_center 实测 | can_place |
|---|---|---|---|
| 2（补给站） | (45, 31) | (46.0, 32.0) | true |
| 3（兵营） | (45, 31) | (46.5, 32.5) | true |
| 5（指挥中心） | (45, 31) | (47.5, 33.5) | true |

- 该公式与旧项目 `tlbr_to_center` 的经验一致（参考：旧
  `src/driver/sc2_driver.py` 与 `src/game/state.py` 的注释）。
- 开局出生点 `(48.5, 28.5)`，指挥中心 size=5 反推 TL=(46,26)、BR=(50,30)；
  在已有基地 footprint 上 can_place=false，说明 can_place 同时检查 footprint
  重叠，不能只信 placement_grid 的值。
- 偶数/奇数尺寸不需要任何奇偶分支，统一 `TL + size/2`。

### 1.4 命令持续性与下一帧生效（M0.5-1/2 部分）

实测（`tools/driver_spike_marine_commands.py`，debug 生成 3 个枪兵，固定 tag）：

| 命令 | 下一帧 orders[0] | 是否持续 |
|---|---|---|
| move(Point2) | `AbilityId.MOVE`，target=Point2 | 持续，直到被替换 |
| attack(Point2)（attack_move） | `AbilityId.ATTACK`，target=Point2（会被吸附/微调） | 持续 |
| attack(enemy unit)（focus_fire） | `AbilityId.ATTACK`，target=敌方 unit tag | 持续 |
| hold_position() | `AbilityId.HOLDPOSITION`，target=0 | 持续 |
| patrol(Point2) | `AbilityId.PATROL`，target=Point2 | 持续 |
| stop() | 下一帧 orders 为空 | 一次清空 |

- 命令在下一帧才反映到 orders，与 §1.2 的框架时序互相印证。
- 对 SCV 发 move 时，若 SCV 正在采集，HARVEST 循环可能先完成再执行 move
  （实测 move 在数帧后才出现在 orders[0]）；CommandPolicy 对工人命令要显式处理
  这个延迟，不能把“未立即出现”当作失败。

### 1.5 orders 原始形态（M0.5-1/4）

- `unit.orders` 是队列；`order.ability.id` 给出枚举，`order.target` 是
  `int`（单位 tag，如矿脉/气矿/敌方单位）或 `Point2`（移动/巡逻目标）。
- 开局 SCV 的自动 order：`HARVEST_GATHER`（target=矿脉 tag）与
  `HARVEST_RETURN`（target=基地 tag）交替出现。这两个是 auto-order 白名单的
  首批候选；完整白名单仍待专测。

### 1.6 creep / visibility 原始数据形态（M0.5-1）

实测（`tools/driver_spike_basic.py`）：

- `state.creep` 与 `state.visibility` 都是 176×160 的 `PixelMap`，与
  placement_grid 同尺寸、同索引。
- 值语义（burnysc2 源码 `sc2/game_state.py`）：
  - creep：0=无菌毯，1=菌毯；
  - visibility：0=Hidden，1=Fogged，2=Visible。
- Terran 开局 `creep[(48,28)]=0`；`visibility[(48,28)]=0`（第一帧全 Hidden，
  driver 转换时不能把 0 误当成“有视野”）。

### 1.7 follow 原子没有原生 SC2 能力

对整份 `game_data.abilities` 扫描（`tools/driver_spike_ability_scan.py`），
`Follow` 关键字**零命中**。spec-003 的 `follow(slot_ref, type?)` 在 M8 只能按
“跟随目标中心变化时重发 MOVE”软件模拟，不能直接映射为单一 ability。

## 2. 尚未实测 / 待办（阻止 M0.5 退出的项）

| 项 | 现状 | 下一步 |
|---|---|---|
| load / unload | debug 生成的医疗艇+枪兵上，`COLONYSHIPTRANSPORT_MEDIVACLOAD`(3126) 与 `COLONYSHIPTRANSPORT_MEDIVACUNLOADALL`(3128) 均返回 `ActionResult.NotSupported` | 用正常训练的医疗艇在真实产能下复测；若仍 NotSupported，换 remap 能力 id（game_data 中 exact 394 button_name=MedivacLoad）并记录到 CommandPolicy |
| use_ability | 医疗艇 `MEDIVACHEAL_HEAL` 尚未在有效目标/射程内测出 orders 变化 | 同上脚本化复测 |
| auto-order 白名单 | 只观察到 HARVEST_GATHER / HARVEST_RETURN | 需专测建完回采、自动索敌/追击、集结跟随、自动修理 |
| 用户接管识别 | 未测 orders 与预期命令指纹差异 | 依赖 M8 前的 orders 专测 |
| CommandPolicy 全表 | move/attack_move/hold/patrol/stop/focus_fire 已有实测行；follow 为软件模拟；load/unload/use_ability 缺实测 | 按 spec-003 动作目录补齐后落 `driver/command_policy.json` 并用 fixture 测试锁定 |

## 3. 已写回项目的结论

- M0.5-6：版本组合写入 `pyproject.toml`（driver 可选依赖 `burnysc2==7.3.0`）。
- ADR-0027：`world_center = TL + size/2`、`br = TL + size - 1` 已在
  `game.coordinates.Placement` 与本节 fixture 中固化，M8 driver 转换函数直接采用，
  不需要奇偶分支。
- ADR-0026：Intent 下一 step 生效的语义与 burnysc2 框架循环一致，M8
  `GamePort.submit_intents` 的实现顺序按 §1.2 落地。
- `GameState` 的 driver 原始层输出：`map_layers` 至少包含
  `creep`（0/1）与 `visibility`（0/1/2）两个 PixelMap 尺寸层，与地图格同索引。
