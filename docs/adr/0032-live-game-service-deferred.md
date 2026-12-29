---
status: 已废弃
date: 2026-08-20
superseded_by: 0034
---

# ADR-0032：LiveGameService 接线推迟到二期，`/api/game/*` 明确标注未接线

- 状态：**已废弃——被 ADR-0034 取代**（service 模式已实现并接线；本 ADR 保留为历史记录）
- 日期：004 修复方案阶段 5.3
- 相关：`core/game_service.py`、`api/app.py`、`run.py`、ADR-0010（会话生命周期）、ADR-0034（取代本 ADR）

## 背景

`driver/live_service.py` 提供了多进程常驻模式（SC2 跑在子进程、FastAPI 常驻父进程），`api/app.py` 也提供了 `/api/game/start|stop|status`。但 `run.py` 从未调用 `set_live_game_service(...)`，所以在实际发布的单进程模式下这三个 endpoint 永远返回 `{"ok": false, "error": "live game service not configured"}`。

同时 `README.md`、`DECISIONS.md`、`AUDIT.md` 声称"会话控制已接入"，驾驶舱规划页还有一个"启动所选地图"按钮直接调它——按下去只会失败。这属于"假成功"的镜像问题：**文档与 UI 承诺了一个未接线的能力**。

接线本身要改进程模型（父子进程 + 状态序列化 + 指令管道），是本轮唯一需要 2–3 天的大改，与阶段 1/2 的"让主链路动得对"相比优先级更低。

## 决定

1. **一期不接线**，`LiveGameService` 保留为二期方案；
2. `/api/game/start|stop|status` 保留并**继续返回明确的未配置错误**（不返回假成功，也不删除路由，避免破坏契约测试与二期兼容）；
3. **撤下所有承诺**：`README.md` / `DECISIONS.md` / `AUDIT.md` 改为"未接线（见 ADR-0032）"；
4. **前端不留死按钮**：规划页在收到 `live game service not configured` 时显示"当前为单进程模式，换地图请重启：`python main.py play --map <地图>`"，而不是"启动失败"；
5. 二期方案（供实施时参考）：`run.py --service` 模式，父进程持有 FastAPI + `LiveGameService`，子进程跑 `RealSc2GamePort` + 完整 `LivePipeline`，state/flow/history/projection 经队列序列化回父进程，指令经管道下发；`RealSc2GamePort.stop()` 的语义由"终止子进程"提供（见 ADR-0031 与该 port 的 docstring）。

## 边界

- 单进程模式下换地图/换种族只能重启进程，这是**已声明的限制**，不是缺陷。
- `stop()` 在单进程模式仍是文档化的 no-op：burnysc2 的 `run_game` 没有受支持的外部中断方式。

## 反例

- ❌ 让 `/api/game/start` 返回 `ok: true` 却什么都不做。
- ❌ 删除路由让前端 404（二期还要用，契约测试也会红）。
- ❌ 文档写"已接入 GameSessionController"而 `run.py` 从未注入 service。

## 验收标准

1. 全仓 grep `/api/game/` 的文档表述都带"未接线"或指向本 ADR；
2. `run.py` 中没有 `set_live_game_service` 调用（一期）；
3. 前端点击"启动所选地图"给出可操作提示而非失败提示。
