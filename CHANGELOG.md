# Changelog

## 待发布

- 增加新版指挥中心，与经典驾驶舱共用对局和执行回执。新版启动器支持原生镜头，战术图可在镜头中断时继续显示。
- 加入本局指挥、任务规划、混编与重整建议，以及按局势选择时机的可选模型委托。
- 增加待机示意地形、独立的前端调度测试、原生画面隔离测试和打包内容检查。
- [困难虫族对照](docs/MATCHES.md)记录一组小样本试验。旧版本测试的配置不同，请分开解读。

## v0.2.0-alpha3 — E2 真机 20 局基线（2026-10-19）

- 固定 AcropolisLE / easy / terran / worker_rush / `--game-seconds 420` / `--macro`，共 20 局：
  **Tie 12 / Defeat 8 / Victory 0**，crashes 0，apply_errors 总计 5，平均对局 406.4s。
  winrate 0% 是真实基线：worker_rush 在 420s 时限内没有打穿 easy zerg，后续 AI/策略改动用
  `--compare` 对比该 JSON 即可。
- 环境说明：第 2 局因笔记本睡眠暂停，`wall_seconds` 异常（27,638s）；result/game_seconds/
  apply_errors 不受影响，已在该局 JSON 中保留原值。
- 新增 `--merge-dir/--merge-glob`：跨批次的逐局 JSON 按 `meta.timestamp` 合并；STATUS.md 增加
  「最近基准（E2）」行（games/winrate/crashes/apply_errors/sha256）。
- 证据：`artifacts/e2-baseline-20261019.json`，sha256=`8594df01ac18852c...`（完整值见 STATUS）。

## v0.2.0-alpha2 — 真机基线（2026-10-19）

- P0-0 五条真机场景全部通过：terran / protoss / zerg `e2e 15`、terran `e2e-worker-rush 20`、
  terran `e2e-events 30`；`target_violations=0`、`unmatched=0`，事件归因到 `zerg/zergling`。
  证据日志与 sha256 见 [`docs/STATUS.md`](docs/STATUS.md)「最近真机证据」。
- 本机 SC2 自动更新到 Base98370 后，Python 启动的 SC2 会立即以 `536936448 (0x20010000)` 退出；
  新增 `scripts/run_p00_external.ps1` + `tools/run_with_external_sc2.py`：PowerShell 外部启动
  SC2，Python 只连接、不启动（2026-10-19 五条 P0-0 即用此路径）。
- 测试数不变：923 passed / 1 skipped；mypy 278 files / 0 error。

## v0.2.0-alpha1 — 2026-10 受控重构

本轮不新增玩法，目标是"这座山先能读、再能改"。完整逐条记录见 `docs/history/`；
当前状态与门禁数字见 [`docs/STATUS.md`](docs/STATUS.md)。

### 行为修复（Phase 1）

- 否定/提问闸：`造兵`/`出兵` 不再被误判为闲聊，`别造兵`/`不用给我造医疗艇` 不会执行。
- 编组：refill 只补 shortfall；每帧刷新编组视图，`GROUP_EMPTY` 能真正触发。
- Flow reload：两阶段事务 + 原子回滚 + 失败重试；released 组可重建、FAILED/DONE 实例可重启。
- 多策略：action 携带 `instance_id`，第二个策略的槽位不再解析到第一个策略的编组。
- 接管检测：ability+target 签名 + TTL，持续 MOVE 不再误报；free 单位可归还，BUILD/REPAIR 不算 idle。
- 投影：按 role 选真实补给建筑（depot/pylon/overlord），支持王虫供给，不再画假 (0,0) 建造点。
- driver：单条失败命令不再吞整批，错误进入 `last_apply_errors`；`_point` 拒绝未解析 tag。

### 架构收敛（Phase 2）

- 删除未接线僵尸层（facade/world/history/recovery/state_store/sink/ports/event_journal，约 -1,050 行）。
- `GamePort` 协议补齐 pipeline 实际读取的成员；`raw_state_to_payload` 归 view，接管检测归 runtime。
- `core/live_pipeline.py` 1220 → 613 行：命令面拆 `core/commands.py`，策略管理拆 `core/strategy_admin.py`。
- 分配器 under-commit 按 `weight_total` 截断；split 交给 allocator（max 生效、失败原子）。
- API 依赖注入：删除 5 个模块级全局与约 20 个 `set_*`，`LiveProviders` + `AppDeps`，两个 app 实例隔离。

### 质量与工具（Phase 3–4）

- `docs/STATUS.md` 由 `tools/gen_status.py` 从真实门禁生成（测试/mypy/ruff/覆盖率）。
- mypy 对 flow/runtime/game/mechanics 启用 strict-ish；CI 用显式 15 包列表检查。
- coverage 门槛 86%（实测见 STATUS）；CI 与本地 `scripts/verify_clean_env.ps1` 同步。
- 驾驶舱 6 请求/秒 → `GET /api/live` 单请求；定时器合并、隐藏页暂停、请求超时。
- `tools/benchmark.py`：离线回放 + 真机矩阵 + `--compare` 回归门禁。

## v0.1.0 — 初版

- game/planner/flow/runtime/driver/agent/api/browser 全链路、三族 catalog、真机 E2E、驾驶舱与 HUD。
- 全量历史记录见 [`docs/history/release-06-变更日志.md`](docs/history/release-06-变更日志.md)。
