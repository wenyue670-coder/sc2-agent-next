---
status: 已实现
date: 2026-08-21
---

# ADR-0034：常驻服务模式——父进程 API + 子进程完整 pipeline

- 状态：已实现
- 日期：service 模式接线迭代
- 相关：ADR-0032（本 ADR 取代其"一期不实施"的结论）、ADR-0031（并发边界）、ADR-0026（driver 步进契约）、ADR-0010（会话生命周期）

## 背景

burnysc2 的 `run_game` 必须跑在**进程主线程**（它安装信号处理器），而且是同步阻塞到对局结束。单进程模式因此有三个后果：

1. `run.py` 的主线程被游戏占住，FastAPI 只能跑在后台线程；
2. `RealSc2GamePort.stop()` 无法实现——没有受支持的外部中断方式（ADR-0032）；
3. 换地图/换种族只能重启整个进程，`/api/game/start|stop|status` 永远返回 `live game service not configured`。

ADR-0032 当时的决定是"推迟二期、明确标注未接线"。本 ADR 实施该二期方案。

## 决定

新增 **`--service` 模式**：父进程常驻 FastAPI + `LiveGameService`，子进程跑 `RealSc2GamePort` + **完整 `LivePipeline`**。

```text
父进程                                   子进程（每局一个）
FastAPI / 驾驶舱                          RealSc2GamePort.start()  ← 阻塞主线程
LiveGameService                            └ sink → LivePipeline.on_raw_state
  ├ updates 队列 ←──────────────────────────  快照（state/flow/history/projection/geometry）
  ├ commands 队列 ──────────────────────────→  命令，由**游戏线程**在帧边界串行执行
  └ reader 线程：把快照存成最新值            └ 结果经 updates 队列带 id 回传
```

### 三个关键性质

1. **子进程跑完整 pipeline**，不是裸 port。旧的 `driver/live_service.py` 骨架只把 `RawGameState` 转成 payload 推回父进程，flow / 编组 / Intent 全都不存在——那不是"服务模式"，只是个取景器。
2. **命令由游戏线程执行**：父进程把命令入队，子进程在 `on_raw_state` 结束后、同一把锁内排空队列。这正是 ADR-0031 描述的二期方案，service 模式天然实现了它——HTTP 线程不再触碰 pipeline 状态。
3. **命令是请求/响应，不是即发即忘**：每条命令带 id，子进程把结果带同一个 id 回传，父进程的 handler 等待到超时。返回 `{"ok": true, "queued": true}` 就是阶段 5 消灭过的"假成功"，不重犯。

### `stop()` 终于有真实语义

`stop_game()` = 终止子进程 → SC2 随之退出。`RealSc2GamePort.stop()` 保持文档化 no-op（进程内无法中断），"停止"这件事由**进程边界**提供，与 ADR-0032 的预告一致。

### 传输取舍：地图层降频

`raw_state_to_payload` 含 `map_layers`（creep / visibility 的完整网格，200×200 量级）。每帧经队列序列化两张整数网格会把带宽吃光，而驾驶舱只用它画半透明叠层。

因此：**state 每帧发送但剥掉 `map_layers` 网格，层数据按 `layer_interval`（默认 2.0 游戏秒）单独发一次**。UI 的菌毯/视野开关照常工作，只是叠层刷新慢一点。这是明确的取舍，不是遗漏。

同理 `history` 是持续增长的曲线，按 `history_interval`（默认 1.0 秒）发送，避免每帧 O(n²) 序列化。

### 代码位置

实现放在 **`core/game_service.py`**，不在 `driver/`：子进程要构造 `LivePipeline`（core 层），而 ADR-0001 的层序里 driver 只能依赖 game。旧的 `driver/live_service.py` 一并删除，避免两个同名类。

## 边界

- **一次一局**：`start_game` 在已有子进程存活时返回失败（ADR-0010 的重复开启防护）。
- 子进程崩溃/退出后，父进程保留最后一份快照并把 `running` 置假；不自动重启（自动重启会掩盖崩溃）。
- 命令超时默认 5 秒。超时只说明"没在时限内拿到结果"，不代表没执行——这一点写在返回值里。
- 单进程模式**继续保留**且仍是默认：它更简单、启动更快，`python main.py play` 行为不变。

## 反例

- ❌ 子进程只跑 port 不跑 pipeline（旧骨架的样子）。
- ❌ 命令即发即忘并返回 ok=true。
- ❌ 每帧把 map_layers 网格塞进队列。
- ❌ 子进程死了自动重启，让崩溃看起来像卡了一下。
- ❌ 把子进程入口放在 `driver/`（会让 driver 依赖 core，违反 ADR-0001）。

## 验收标准

1. `tests/core/test_game_service.py`：命令分发表（用真实 LivePipeline + FakePort，不需要 SC2）、更新消息处理、请求/响应与超时路径；
2. 真实 `multiprocessing` 冒烟：用可注入的假 port 工厂启动子进程，验证 spawn 传参、队列、reader 线程与命令往返都成立（无需 SC2）；
3. 真机：`python main.py play --service`，经 `/api/game/start` 开局、`/api/state` 看到真实帧、`/api/game/stop` 真的结束对局；
4. README / DECISIONS / AUDIT / SCOPE 撤销"未接线"标注，ADR-0032 标记为被本 ADR 取代。
