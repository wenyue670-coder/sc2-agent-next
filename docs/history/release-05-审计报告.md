> **历史快照**（2026-10-18 移入 `docs/history/`）：内容反映当时状态，勿作为现状引用。
> 现状见 [STATUS.md](../STATUS.md)，架构见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

# 05 审计报告

## 结论

- 依赖红线：✅ 有自动化检查
- 测试基线：`549 passed, 0 failed, 0 skipped`（全部历史偏差关闭后测得；`tests/` 与 CI 常驻版本库，见 ADR-0030。历史：397 → 438 → 464 → 520 → 525 → 531 → 538 → 549）
- 真实 E2E：三族 `worker_rush` + 目标语义 + 战斗事件 + 微操共六条全部 `PASS`（SC2 `Base97579` / `AcropolisLE`），含**命令语义断言**：目标非 (0,0)、落在可行走区域内、被点名单位出现匹配 order 且目标在吸附容差内；实测 `target_violations=0`、`unmatched=0`，worker-rush 场景 54/54 order 匹配、攻击目标与敌方出生点距离 0.00。证据覆盖当前 HEAD
- 关键问题已修复，仍存在非阻断偏差

## 已修复

- Flow 提交门禁
- Planner 种族硬编码
- FlowRuntimeExecutor 核心语义
- Flow action → Intent → SC2 命令链路
- GroupManager 接入 TaskAllocator
- 崩溃恢复支持从空 executor 重建
- API 接入 GameSessionController
- 编译器 type_ref / `(slot,type)` / share 校验
- Driver 命令覆盖
- LayerComputer / Constraint / 原子语义 / 用户接管 / API fake 标记
- 前端驾驶舱 + 桌面 HUD
- `run.py` 拆分为薄 CLI + `core/LivePipeline`
- 真实 E2E 从"不崩"升级为"行为正确"（目标语义 + order 匹配断言，004 阶段 2）
- 原子数据依赖契约与编译期死边/可达性检查（004 阶段 3）
- 三族机制不再走人族硬编码（004 阶段 5）
- 游戏事件接线：`engaged` / `under_attack` / `event_occurred` / `user_cancel` 有真实数据（ADR-0033）
- 事件归因：driver 事件流补上精确伤害量、攻击者类型、敌方死亡与敌方进入视野，新增 `damaged_by` 原子（ADR-0035）
- 常驻服务模式：`--service` 下 `/api/game/start|stop|status` 可远程开局 / 换图 / 换种族 / 中途停止（ADR-0034）
- 驾驶舱实时地图（真实可玩区域 + 图层开关 + 区域/矿区/出生点/战术线）、生产泳道、事件面板、Flow 退出原因
- 设置页保存的策略 / 自动运营 / 游戏秒数不再被启动逻辑静默忽略，命令行参数优先（ADR-0037）
- 全仓 `ruff` / `mypy` / `pytest` 通过

## 仍存在的边界

以下都是**明确的取舍或已知边界**，不是待修的缺陷；每一条都有对应的 ADR 记录理由：

- **投影不建模**：采集饱和曲线、反应堆与多列并行生产、时空加速、女王注卵（ADR-0036）。投影回答的是「大概什么时候凑够钱、会不会卡补给」这类时机问题，不是经济模拟器。
- **事件归因是启发式近似**：飞弹 / 溅射 / DoT 当帧可能取不到攻击者，看不见的击杀不可知，同帧只报一次，伤害来源只有 3 秒窗口（ADR-0035 §边界）。
- **地图区域是近似**：由出生点 + 气矿簇 + 高度图 + pathing 推导，无 L0 精确分区（SCOPE）。
- **桌面 Overlay 点击穿透是 Windows best-effort**（`tools/hud_overlay.py --click-through`，`WS_EX_TRANSPARENT`），未在全部窗口模式下验证。
- **参考级 E2E 不随每次改动回归**：主链路只承诺 C1 三个脚本，另外 15 个 `e2e-*` 场景按需运行（SCOPE / ADR-0030）。其中 `e2e-morph-nongas`（毒爆虫）已知不通过，定性为游戏 / debug 环境限制。
- **不模拟战斗结果**：全局红线，任何时候不得回退。

## 本轮关闭的历史偏差

AUDIT 曾列 8 条非阻断偏差，现已全部关闭。其中三条在关闭时发现**原描述本身就是错的**：单位集群叠层不是「没做」而是被 `UnitFilter` 缺归属维度挡住；热重载不是「全部重置」而是已保留一半、真正缺的是 `live_editable` 从没被读取；`Sc2GamePort` 不是「待替换的桩」而是端口接口。详见 `AUDIT.md`。

详见 `sc2_agent_next/AUDIT.md`。