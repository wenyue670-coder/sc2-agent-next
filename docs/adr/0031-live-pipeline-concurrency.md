---
status: 已实现（一期）
date: 2026-08-20
---

# ADR-0031：LivePipeline 的并发边界——一把可重入锁（一期），命令队列（二期）

- 状态：已实现（一期）
- 日期：004 修复方案阶段 5
- 相关：`core/live_pipeline.py`、ADR-0025（runtime 协调层）、ADR-0026（driver 步进契约）

## 背景

主链路里有两个线程：

- **游戏线程**：burnysc2 的 `on_step` 同步调用 `LivePipeline.on_raw_state`，在一帧内同步单位池、刷新编组、评估 Flow、提交 Intent；
- **HTTP 线程**：uvicorn 处理驾驶舱/HUD/语音请求，调用宏命令、附加战术、打补丁。

两者操作同一批可变对象（`UnitPool`、`GroupManager`、`FlowEditor.assembly`、`FlowRuntimeExecutor.strategies`）。原先只有一把 `_lock` 保护"最新状态快照"这三个只读 provider，**所有变更路径都没有同步**。典型交错：HTTP 线程在 `apply_patch` 改 assembly 的同时，游戏线程正在 `model_dump_json()` 比较并编译它；或者宏命令在遍历编组时，游戏线程正在增删编组成员。

## 决定

**一期（已实现）**：一把可重入锁 `LivePipeline._mutex`。

- `on_raw_state` 整帧持锁；
- 所有变更入口用 `@_synchronized` 装饰：`runtime_handler`、`submit_direct_command`、`set_macro_enabled`、`expand_now`、`build_production_now`、`build_supply_now`、`build_air_production_now`、`train_unit_now`、`move_group_now`、`research_now`、`cancel_production`、`register_strategy`、`apply_strategy`、`apply_patch`；
- 锁**必须可重入**：公开命令之间存在调用（`build_production_now` → `build_supply_now`），非重入锁会自死锁；
- `/api/flow/patch` 不再直接拿到 `FlowEditor`：API 收到的是 pipeline，补丁经 `LivePipeline.apply_patch` 在锁内应用；
- 只读 provider 继续用原有的 `_lock` 保护快照字段。

**二期（未实现）**：把变更操作改为命令队列，由游戏线程在帧边界串行消费，HTTP 线程只入队并等待结果。届时 `_mutex` 可移除。

## 边界

- 粗粒度锁会让 HTTP 请求等待一帧的处理时间。本项目帧率远低于瓶颈（`step_delay` 默认 0.04s），可接受。
- 锁不保护 `port.submit_intents` 的队列本身——那是 `queue.Queue`，本身线程安全。
- 锁不解决"命令在帧中间生效"的语义问题（命令可能基于上一帧状态做决策），那是二期命令队列要解决的。

## 反例

- ❌ 用非重入 `Lock`（`build_production_now` 立刻死锁）。
- ❌ 只锁 `on_raw_state` 不锁命令入口（等于没锁）。
- ❌ 把 `FlowEditor` 直接交给 API，绕过 pipeline 的锁。

## 验收标准

1. `tests/runtime/test_live_pipeline_hygiene.py::test_every_mutating_entry_point_is_synchronized` 检查全部入口被装饰；
2. 同上文件的并发测试让两个线程同时跑帧与命令，不得抛异常或死锁；
3. `test_reentrancy_holds_for_nested_commands` 证明嵌套命令不死锁。
