# SCOPE

## 唯一受支持的主链路

```text
SC2
  → RealSc2GamePort（burnysc2，start() 同步阻塞直到对局结束）
  → RawGameState
  → LivePipeline（enrich + 地图区域 + 事件差分 + flow + intent，整帧持锁，见 ADR-0031/0033）
  → FlowRuntimeExecutor（EvaluationContext：敌方位置 / 区域 / catalog / 事件）
  → Intent（无目标或无单位的动作不生成 Intent）
  → RealSc2GamePort.submit_intents（入队即 ok；未生效记入 last_apply_errors）
  → SC2
```

配套前端：

- `/` 完整驾驶舱
- `/hud` 玩家 HUD / 桌面透明 Overlay
- `/setup` 首次设置向导（密钥只显示掩码，留空表示不修改）

## 主链路已实现的范围（含 V1 声明外的扩展，追认见 ADR-0029）

| 能力 | 状态 | 精度/边界 |
|---|---|---|
| 三族主链路（worker_rush / 宏运营命令 / 编组） | 已实现 | 单位类型来自 catalog |
| race 机制判定（build/train/supply/build_time） | 已实现 | 全部 catalog 驱动（`GenericRaceMechanics`） |
| 地图区域（main_base / natural / enemy_natural / enemy_base / ramp / 矿区 / 路口） | 已实现 | 由真实 start_locations + 气矿簇 + 高度图 + pathing 推导，属**近似**：无 L0 精确分区 |
| 生产投影（planner） | 已实现 | 经济/生产模型见 ADR-0036：采集收入、按 `build_time` 的训练时长、下单即占补给、补给站完工才供给，全部经 `mechanics` 求解；收入速率为**真机实测值**（矿物 0.9 / 气矿 0.9 每工人每秒，见 ADR-0036）；**不建模**矿点距离、饱和曲线、MULE、反应堆并行 |
| 种族特殊机制（投影内） | 已实现 | 虫族：幼虫经济（每基地节拍 9.9s 与上限、幼虫消耗、一卵两狗、drone 变建筑扣工人），开局幼虫数从快照读取（实测 3）；星灵：六个 gateway 单位的折跃冷却全部真机实测（23.57 / 22.50 / 35.36 两档），`production_time()` 在折跃门研究完成后取用。**不建模**：女王注卵、时空加速（均属操作层）。`model_gaps()` 仍由 catalog 推导——新增折跃单位会重新报缺口 |
| 语音输入 / LLM 指令 | 已实现 | 依赖外部服务；无密钥自动降级为本地确定性技能 |
| 规划工作台、战术生成与编辑 | 已实现 | 生成结果必须过编译期静态闸才能附加 |
| 游戏事件（engaged / under_attack / damaged_by / event_occurred / user_cancel） | 已实现 | runtime 帧差分（ADR-0033）+ driver 事件流（ADR-0035：精确伤害量、攻击者归因、敌方死亡 `enemy_lost`、`enemy_entered_vision`）；归因为**启发式近似**（当帧取不到指向目标的敌方命令时为空）、看不见的击杀不可知、同帧只报一次、`unit_damage_sources` 3 秒窗口 |
| `/api/game/start\|stop\|status`（远程启停 / 换图） | **已实现** | 需以 `--service` 启动常驻模式（ADR-0034）；子进程跑完整 pipeline，命令请求/响应，`stop` 终止子进程 |
| `RealSc2GamePort.stop()` | **文档化 no-op** | burnysc2 无受支持的外部中断方式，"停止"由 service 模式的进程边界提供，见 ADR-0034 |

## 不在主链路内（实验性/参考）

- `constraint` 全量规则
- `tactical_map` 高级空间分析（cluster_centers / nearest_units 等已实现但主链路未使用）
- `runtime` 崩溃恢复 / 历史回放的完整集成
- 完整 E2E 场景套件：主链路只承诺 `tools/e2e_real.py` / `tools/e2e_worker_rush_target.py` / `tools/e2e_events_real.py` 三个（与下文"工程纪律"一致）；`main.py` 里另外 15 个 `e2e-*` 场景脚本（micro / transport / kiting / build / research / morph×4 / cancel×4 / squad）是**参考级**真机验证，不承诺随每次改动回归

这些模块保留代码和测试，但不承诺作为主链路的一部分维护。

## 工程纪律

- 主链路代码必须通过 `ruff check` / `ruff format --check` / `mypy` / `pytest`，权威门禁是 `scripts/verify_clean_env.ps1`；
- 测试常驻版本库，只在打包时排除（ADR-0030）；**云端 CI 未启用**（Q3-A 决策），`.github/workflows/ci.yml` 仅为手动触发的参考流程；
- 主链路必须通过 `tools/e2e_real.py`（含目标语义断言）、`tools/e2e_worker_rush_target.py` 与 `tools/e2e_events_real.py`；
- 新增功能不得破坏主链路；
- 文档状态必须与实现同步：代码已发布而文档仍写"草案/尚未实现"按缺陷处理。
