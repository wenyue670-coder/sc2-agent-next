> **历史快照**（2026-10-18 移入 `docs/history/`）：内容反映当时状态，勿作为现状引用。
> 现状见 [STATUS.md](../STATUS.md)，架构见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

# 004 修复与加固方案

- 状态：**已实施**（阶段 0/1a/1b/2/3/4/5 已提交；5.3 LiveGameService 接线按 ADR-0032 推迟二期）
- 依据：上一轮代码审计（AUDIT.md 未覆盖的新发现）+ `docs/重构共识总览.md` §5 红线 + `docs/plan/003-acceptance-criteria.md`
- 适用范围：`sc2_agent_next` 主链路及其文档体系
- 红线（修复期间）：不改功能面、不加新特性；每阶段独立提交；文档与代码同步变更
- 实施记录见文末"实施结果"一节；每阶段的验收证据写在对应提交说明里

---

## 第一部分：思路

一句话：**把"关卡制"（过关即拆）改回"闸门制"（闸门常驻，每次改动重新过闸），并在语义层和契约层各加一道新闸。**

三条原则：

- **P1 闸门常驻**：测试与 CI 是常驻约束，不是一次性验收仪式。任何"发布给玩家"的操作必须与"保留开发闸门"分离——分离点在打包脚本，不在版本库。
- **P2 语义优先于广度**：先让主链路"动得对"（目标、敌人、区域语义正确），再谈三族/语音/规划等广度。验证从"不崩"升级为"按预期行为"。
- **P3 文档与实现同源同态**：文档是唯一依据（docs-first），因此文档状态必须跟实现同步推进（草案→已确认→已实现），禁止"代码已发布、文档仍草案"的双态漂移。

三个原则分别对应三个问题的机制性修复：P1 → 恢复并锁死门禁；P2 → 接线修复 + E2E 语义断言；P3 → 文档单点化与状态收口。

---

## 第二部分：大致方案（阶段总览）

| 阶段 | 名称 | 解决什么 | 工作量 | 优先级 |
|---|---|---|---|---|
| 0 | 恢复闸门 | tests + CI 被删、门禁失效 | 0.5d | 必须，一切前提 |
| 1 | 主链路语义修复 | `_build_context` 未接线 → (0,0) 目标、死分支 | 1.5d | 必须 |
| 2 | E2E 语义断言升级 | 冒烟测试测不出语义错误 | 1.5d | 必须 |
| 3 | 原子数据依赖契约 | "合法但无数据"的策略从机制上不可再犯 | 1d | 应当 |
| 4 | 文档单点化与状态收口 | 多副本漂移、草案永不确定 | 1d | 应当 |
| 5 | 范围与卫生收口 | 种族硬编码、假成功、线程、密钥、打包 | 2–3d | 应当（5.3 另计二期） |

依赖关系：

```text
阶段 0 ──► 阶段 1 ──► 阶段 2 ──► 阶段 3（主线，约 4.5–5.5d）
   │
   └──► 阶段 4（可与主线并行）
   └──► 阶段 5（可与主线并行；5.3 LiveGameService 接线为二期）
```

完成判据（总体）：

1. `scripts/verify_clean_env.ps1` 全绿，且删除任何一行接线会使某个测试变红；
2. 真机 E2E 断言覆盖"目标点语义"，负向验证（目标=(0,0)）确实失败；
3. 全仓文档状态与实现一致，无过期数字、无过期副本。

---

## 第三部分：详细方案

### 阶段 0：恢复闸门（0.5d）

**目标**：`pytest` 重新收集到测试、CI 配置恢复、`verify_clean_env.ps1` 全绿。

**步骤**

1. 恢复被删资产（git 历史里都在）：
   ```bash
   git revert --no-commit 7f65cce f2d4ace   # 恢复 tests/ 与 .github/workflows/ci.yml
   git commit -m "revert: restore tests and CI gates"
   ```
2. 建立实测基线：
   ```bash
   python -m pytest -q
   python -m ruff check . && python -m ruff format --check . && python -m mypy .
   powershell -ExecutionPolicy Bypass -File scripts/verify_clean_env.ps1
   ```
3. 修复恢复后暴露的环境差异（预期会有）：
   - pytest-asyncio：若测试用 `@pytest.mark.asyncio`，在 `pyproject.toml` 补 `asyncio_mode = "auto"`（或按失败信息处理）；
   - Python 3.14 与 pyproject 声明的 3.12 差异：逐条修复并单独提交，不改测试语义；
   - 任何"测试本身写错"的修复要留注释，禁止为了让测试变绿而放松断言。
4. 文档同步（数字与现状一致）：
   - `AUDIT.md`、`README.md`、`docs/release/05-审计报告.md` 中 "146/151 passed" 改为实测值，并注明"tests/ 已恢复，门禁重新生效"。

**验收**

- `verify_clean_env.ps1` 退出码 0；
- `git log` 出现 revert 提交；`tests/` 与 `.github/workflows/ci.yml` 存在；
- `grep -r "146 passed\|151 passed"` 无旧数字残留。

**风险**：低。两个 commit 是最近提交，后续无同路径改动，revert 不会冲突。恢复的测试在当前环境有失败属预期（见步骤 3），按失败逐条修即可。

---

### 阶段 1：主链路语义修复（1.5d）

**目标**：四个内置策略在 live 下拿到真实数据——敌人位置、区域中心、己方基地判定。

**步骤**

1. `runtime/executor.py::_build_context` 接线：
   - `enemy_unit_positions`：`[u.pos for u in game_state.units if u.owner not in (0, -1)]`（-1 为中立，防止矿脉/岩石拉偏敌中心）；
   - `events`：V1 `GameState` 无事件字段，live 路径暂不供给（见阶段 3 依赖表，标记"V1 未供给"）；依赖事件的原子在 live 下返回 False，属文档化行为；
   - `tactical`：新增可选参数传入（见下）。
2. 新增 `tactical_map/live_regions.py`：`build_live_regions(map_geometry, own_units, own_buildings) -> LiveRegions`。
   - `main_base` → 己方城镇大厅中心（catalog `roles` 含 `town_hall` 且 owner==0；无则己方单位质心）；
   - `enemy_natural` / `enemy_main` → `start_locations` 中离己方质心最远的出生点（SC2 起始点数据已含在 `map_geometry`）；
   - `ramp` → 己方与敌方出生点中点（**显式标注为近似**，V1 无 L0 地图数据）；
   - 接口对齐 `flow/atoms.py` 的消费方式：`.regions`（dict）+ `.region_center(region_id)`。
3. `core/live_pipeline.py`：
   - 持有 `_live_regions`，在 `port.map_geometry` 就绪后构建/刷新（geometry 每局一次）；
   - `executor.step(enriched, tactical=...)` 传参（`FlowRuntimeExecutor.step` 增加可选参数，默认 None，保持旧测试兼容）；
   - `_ensure_group_and_strategy` 的 `anchor=Point2(0,0)` 改为己方基地中心（复用 `build_live_regions` 的 main_base 计算）。
4. `flow/atoms.py` 语义修正：
   - `region_center` 无数据时返回 **None** 而非 `Point2(0,0)`（危险默认值）；
   - `has_ready_base`：改为 `owner==0` + catalog `roles` 含 `town_hall` + `progress >= 1.0`；
   - 同步更新 spec-003 中两个原子的语义描述。
5. `runtime/action_intent.py`：target 为 None 时**不生成 Intent**（而非生成到 (0,0) 的 Intent），并加保护性单测。
6. 新增回归测试：
   - `tests/runtime/test_live_context.py`：夹具 GameState（含敌方单位、中立单位、己方基地）→ context 字段非空且不含中立；`region_center("main_base")` 等于基地中心；
   - `tests/flow/test_atoms.py` 补 `has_ready_base`（敌营不算、无基地为 False、在建基地不算 ready）。

**验收**

- 单测全绿（含新增）；
- 真机 E2E（阶段 2 升级后）中 worker_rush 的 ATTACK 目标 ≠ (0,0) 且接近敌方出生点；
- bio_push advance 的 move 目标落在 `playable_area` 内。

**风险**：中。`region_center` 返回语义从 `Point2(0,0)` 改为 None 会影响存量测试，需同步修正；`ramp` 近似点要写入文档避免误解。地图 geometry 第一帧后才可用，未就绪时 region 原子返回 None（不产生 Intent），这是安全降级。

---

### 阶段 2：E2E 语义断言升级（1.5d）

**目标**：真机 E2E 从"不崩"升级为"行为正确"，成为常驻的第二道闸。

**步骤**

1. `tools/e2e_framework.py` 增加 `IntentRecorder`：挂在 `pipeline.on_intents_submitted`，记录 `(kind, unit_refs, target, game_time, seq)`。
2. `tools/e2e_real.py` 新增断言（默认开启，`--no-semantic` 可关）：
   - 每个 move/attack/patrol Intent 的 target 非空且 ≠ `Point2(0,0)`；
   - target 落在 `port.map_geometry.playable_area` 内；
   - Intent 提交后 10 帧内，`intent.unit_refs` 对应的**己方**单位 orders 出现匹配 ability，且 order.target（Point2）与 intent.target 距离 ≤ 2.0（SC2 目标吸附容差）；
   - orders 检查限定 owner==0。
3. 新增语义场景脚本：
   - `tools/e2e_worker_rush_target.py`：`debug_spawn_units` 在已知坐标生成敌方单位 → worker_rush → 断言 ATTACK 目标 ≈ 敌方坐标（容差内）；
   - bio_push 场景（可选）：断言 advance 目标 ≈ enemy start_location。
4. 负向验证（一次性）：临时把敌方位置改回 (0,0)（或注入假 context），确认新断言**失败**；记录运行证据后还原。

**验收**

- `python main.py e2e 15 --strategy-ref worker_rush --race terran/protoss/zerg` 三者均 PASS 且含新断言；
- 负向验证记录在阶段提交说明里。

**风险**：中。SC2 目标吸附/寻路微调可能导致偶尔超容差——若 10 帧内不稳定，放宽到 20 帧与容差 3.0，但断言"≠(0,0) 且在 playable_area 内"不允许放宽。

---

### 阶段 3：原子数据依赖契约（1d）

**目标**：让"原子需要什么上下文数据"成为契约的一部分，从机制上杜绝静默空数据。

**步骤**

1. `docs/spec/003-step-schema-and-atom-catalog.md` 新增章节"原子数据依赖表"：
   每个 PredicateAtom 一行：`op | 依赖 ctx 字段/外部数据 | live V1 是否供给 | 未供给时语义`。
   （例：`enemy_count_near → ctx.enemy_unit_positions → 供给 → -`；`engaged → ctx.events → 未供给 → 恒 False`。）
2. `flow/atoms.py` 增加常量 `ATOM_DATA_DEPS: dict[str, frozenset[str]]`，与文档表一一对应（文档为权威，代码为其执行编码）。
3. 新增 `tests/flow/test_atom_data_deps.py`：
   - 文档表与 `ATOM_DATA_DEPS` 一致（解析 spec md 或人工对照断言）；
   - 编译全部内置策略 → 收集其原子依赖 → 用 `LivePipeline`/`FlowRuntimeExecutor` 构建的 context 逐项断言"live 供给"的字段非空。
4. （可选，不阻塞）`FlowCompiler` 在编译时对"依赖未供给原子"输出 warning 列表，供 authoring 工具展示。

**验收**

- 删除 `_build_context` 里任何一行接线 → `test_atom_data_deps` 变红（负向验证一次）；
- 文档表与代码常量一致。

**风险**：低。纯增量，不改运行语义。

---

### 阶段 4：文档单点化与状态收口（1d）

**目标**：文档树唯一、状态与实现同态、范围漂移有决策记录。

**步骤**

1. 顶层过期副本处理：
   - `diff` 确认顶层 `adr/ plan/ spec/ release/` 确为旧快照；
   - 顶层只留一个 `README.md` 指针（"权威文档在 `sc2_agent_next/docs/`"），其余删除或移入 `sc2_agent_next/docs/archive/`（推荐后者，保留历史）。
2. 状态收口（逐文件）：
   - `docs/spec/README.md`：草案 v0.2 → **已实现**（作为代码依据），删除"确认前不作为正式编码依据"；
   - `重构共识总览.md`：头部"尚未实现，确认前不写正式代码"改为已实现说明；§3 ADR 状态表补"已实现/已废弃"；
   - `docs/adr/README.md`：状态列更新（0001/0002/0003/0006/0008/0009/0010/0013/0022/0023/0024/0025/0026/0027/0028 → 已实现；其余维持原标记）；
   - `DECISIONS.md` §6 目录说明改为现状；§8 中 load/unload/use_ability 的 pending 状态与真机实测结果对齐；
   - `SCOPE.md` 与 README 主链路清单核对一致。
3. 新增决策记录（范围漂移追认）：
   - `docs/adr/0029-v1-scope-extensions.md`：三族 worker_rush/macro、语音、规划工作台、战术生成/编辑等超出原"V1 仅 Terran"范围的项目，记录为已实现扩展；
   - `docs/adr/0030-test-assets-policy.md`：测试与 CI 常驻 repo；发布包由 `scripts/package.ps1` 排除，禁止从版本库删除测试。

**验收**

- 顶层无过期副本（或已归档）；全仓 grep 无过时数字与"尚未实现"字样；
- ADR README 状态列与实际一致。

**风险**：低。纯文档操作，注意 `git mv` 保留历史。

---

### 阶段 5：范围与卫生收口（2–3d；5.3 二期另计）

**目标**：消除主链路中"既依赖又免责"的模块、假成功接口、线程裸奔、密钥暴露、脏打包。

**步骤**

1. **mechanics 种族化（0.5d）**
   - `mechanics/__init__.py` 增 `get_mechanics(race)`；`mechanics/base.py` 增 `GenericRaceMechanics`（基于 catalog 的 roles/costs/requires 通用实现）；
   - `core/live_pipeline.py` 两处 `TerranMechanics()`（`_setup_editor`、`_maybe_recompute_projection`）替换为 `get_mechanics(self.config.race)`；
   - `SCOPE.md` 注明：P/Z 投影为近似实现。
2. **RealSc2GamePort 收口（0.5d）**
   - docstring 改为真实语义（同步阻塞，start 返回即对局结束）；
   - `stop()`：spike 验证 burnysc2 的 leave/terminate 行为；若不可靠则保持 no-op 并文档化"停止只经 LiveGameService.terminate"；
   - `submit_intents`：`_apply_intent` 中未匹配到任何单位的 intent 记入 `last_apply_errors`（API `/api/health` 或日志可查），不再无条件 `ok=True`。
3. **LiveGameService 接线（二期，2–3d，可选）**
   - 方案：`run.py` 增 `--service` 模式——父进程 FastAPI + `LiveGameService`；子进程跑 `RealSc2GamePort` + 完整 `LivePipeline`；状态/flow/history/projection 经 queue 序列化回父进程，指令经管道下发；
   - 若不实施：README 撤下 `/api/game/start|stop|status` 承诺，endpoint 保留并返回"未接线"。
4. **并发边界（0.5d，一期方案）**
   - `LivePipeline` 增 `_mutex = threading.RLock()`；`on_raw_state`、`runtime_handler`、`apply_strategy`、`submit_direct_command`、宏命令系列、`_reload_flow` 全部进入同一把锁；provider 读取沿用现有 `_lock`；
   - 二期（正道）：API 变更操作改经 command queue 由游戏线程串行执行。
5. **安全与日志卫生（0.5d）**
   - `api/app.py` `/api/setup/status`：`api_key` 只返回掩码（前 6 后 4）+ `has_api_key` 布尔；`browser/static/setup.js` 同步改（提交时若留空表示不修改原值）；
   - `/api/shutdown` 要求请求体 `confirm: true`；
   - `core/live_pipeline.py`、`driver/real_game_port.py` 的 `print()` 改为 `logging`（模块级 logger）。
6. **重新打包（0.5d）**
   - `scripts/package.ps1` 的 `$ExcludeNames` 增 `"tests"`；打包后自动校验 zip 内不出现 `.git/ __pycache__/ .mypy_cache/ logs/ config.json/ tests/`；
   - 重新生成并替换工作区 `sc2_agent_next.zip`。

**验收**

- 全仓无 `TerranMechanics()` 硬编码于 LivePipeline；`submit_intents` 失败可见；`/api/setup/status` 无完整密钥；新 zip 解包检查清单通过。

**风险**：中。5.2 stop() 依赖 burnysc2 实测结论；5.4 粗粒度锁可能引入吞吐损耗（本项目帧率远低于瓶颈，可接受）；5.3 复杂度高，明确二期。

---

## 附：执行顺序与提交策略

- 主线：阶段 0 → 1 → 2 → 3，每阶段至少一个独立提交/PR，说明里附验收证据；
- 阶段 4、5（除 5.3）可与主线并行穿插；
- 每个阶段完成后重跑 `verify_clean_env.ps1` 与真机 E2E，二者全绿才进入下一阶段；
- 修复期间禁止顺手加新功能——任何"顺手"改动单独成提交并在说明中标注。

---

## 实施结果

### 提交序列

| 提交 | 阶段 | 内容 |
|---|---|---|
| `revert:` | 0 | 恢复 `tests/`（43 文件）与 `.github/workflows/ci.yml` |
| `chore(gate):` | 0 | 实测基线（266 passed）+ CI 补 `ruff format --check` |
| `chore(gate):` | 0 补 | `pytest.importorskip("sc2")` + CI/verify 脚本装 `[driver]` extra |
| `fix(runtime):` | 1a | `_build_context` 接线、None 语义、`has_ready_base`、Intent 守卫 |
| `fix(runtime):` | 1b | 复用 `regions_from_geometry` 接入 `SpatialIndex`、`coalesce`、hold_ramp/参数默认值 |
| `test(e2e):` | 2 | 结构化 order 目标、`IntentVerifier`、worker_rush 目标场景、常驻负向验证 |
| `feat(flow):` | 3 | `ATOM_DATA_DEPS` 契约 + 编译期死边/可达性/动作参数校验 |
| `chore(hygiene):` | 5 | mechanics 种族化、单锁、密钥掩码、shutdown 确认、print→logging、干净打包 |
| `docs:` | 4 | 顶层副本删除、状态收口、ADR-0029~0032 |

### 计划之外发现并修复的问题

实施过程中，新加的闸门立刻抓到了原方案没有列出的缺陷，一并修掉：

1. **`enemy_center` 也在伪造 (0,0)**，而 worker_rush 恰恰只用它；且 burnysc2 只报告"当前可见"敌人，开局必然为空 → 新增 `coalesce` 原子作为显式回退（阶段 1b）。
2. **`ctx.tactical` 的鸭子类型是三件套**（`group_center` / `regions` / `region_center`），只做两件会在 live 的宽 try/except 里被吞成全策略静默停摆 → 给 `SpatialIndex` 补 `regions`（阶段 1b）。
3. **`hold_ramp` 把参数名当区域 id** 用（`args: ["hold_region"]`），反击永远没有目标（阶段 1b）。
4. **编译器从不把 `ParamSpec.default` 填进 `ir.params`**，未显式传入的参数在运行时是 None，读它的判据静默变假（阶段 1b）。
5. **`UNITS_LOST` 边无人产生**，bio_push / hold_ramp 的 `retreat` 步永不可达——两者的描述都写着"兵力不足撤退"（阶段 3）。
6. **动作参数里的表达式从不校验**：只有 `branch.when` 走原子目录校验（阶段 3）。
7. **order 目标只存 `str(order.target)`**，"order 目标与 intent 目标距离 ≤2"根本算不出来（阶段 2 前置）。
8. **恢复的 CI 本身会红**：`tests/driver/test_real_port_convert.py` 直接 `import sc2`，而 CI 只装 `[dev,api]`（阶段 0 补）。
9. **打包排除清单只匹配顶层**：旧发行包实测含 `.git` 174 项、`.mypy_cache` 533 项、`__pycache__` 117 项、`tests` 91 项（阶段 5）。
10. **`/api/flow/patch` 绕过 pipeline 锁**（API 直接持有 `FlowEditor`）；`runtime_handler("refill_group")` 对未知编组抛 KeyError → HTTP 500（阶段 5）。

### 与原方案的偏差

| 原计划 | 实际做法 | 原因 |
|---|---|---|
| 新建 `tactical_map/live_regions.py` 自己算 main_base/enemy_natural/ramp | 复用 `planning/geometry.py::regions_from_geometry`，只在 `runtime/live_tactical.py` 做类型适配 | 该算法已存在且更强（气矿簇 + 高度图 + pathing 提取路口），重写会产生第二个更差的真相；`tactical_map` 在 ADR-0001 层序里低于 `planning`，不能反向依赖 |
| `region_center` 改为返回 None | None 语义放在**原子层**，`SpatialIndex.region_center` 保持严格抛 `KeyError` | spec-003 §4.4 与 `tests/tactical_map/test_spatial_tools.py` 锁定了严格语义，改它会把阶段 0 刚恢复的测试弄红 |
| target=None 就不生成 Intent | 只对**目标类** kind 生效（move/attack/patrol/focus_fire/follow/load） | `hold_position`/`stop`/`unload`/`use_ability` 天生无目标，一刀切会打掉已通过真机验证的动作 |
| 负向验证做一次、留运行记录 | 语义校验抽成纯模块 `tools/e2e_semantics.py`，反向用例写成常驻测试 | 一次性手工验证不留约束；常驻测试让"(0,0) 必须判红"永久成立 |
| 阶段 4 用 `git mv` 归档旧副本 | 直接删除，只留顶层指针 `README.md` | 顶层副本不在 git 仓库内（workspace 根无 `.git`），没有历史可保留；49 个文件里 44 个逐字节相同，其余 5 个更旧，归档等于把陈旧副本搬进仓库 |
| 阶段 5.3 二选一 | 推迟二期 + 撤下 README/DECISIONS/AUDIT 承诺 + 前端不留死按钮 | 见 ADR-0032 |

### 门禁实测（本机）

```text
python -m pytest -q            -> 329 passed   (阶段 0 基线 266 + 63 个新增回归/契约测试)
python -m ruff check .         -> All checks passed
python -m ruff format --check  -> all files already formatted
python -m mypy .               -> Success: no issues found in 157 source files
scripts/package.ps1            -> Created dist/sc2_agent_next.zip (0.42 MB); verified no excluded entries
scripts/verify_clean_env.ps1   -> CLEAN ENV OK   (全新 venv + [dev,api,driver]，四项检查全绿)
```

`verify_clean_env.ps1` 全绿即满足本方案"完成判据 1"；判据 2（真机 E2E 语义断言 + 负向验证）：负向部分常驻在
`tests/tools/test_e2e_semantics.py`，正向部分已在真机执行完毕（见下"真机验收结果"）；判据 3（文档状态与实现一致）由阶段 4 完成。

环境注记：Python 3.14 + Windows 且以受限令牌运行时，`tests/game/test_map_registry.py` 与
`tests/api/test_app.py::test_setup_config_route` 会因 `os.mkdir(dir, 0o700)` 被翻译成 owner-only ACL 而报
`PermissionError`；以正常令牌运行全绿，非代码缺陷（ADR-0030 记录了"环境问题必须定性、不得放松断言"）。

### 真机验收结果（已执行）

环境：`C:\Program Files (x86)\StarCraft II`（客户端 `Base97579`），地图 `AcropolisLE`（2019 S3 天梯图池），
`realtime=False`，`game_time_limit=15`（场景脚本 20）。

```text
terran   frames=84  own_start=(33.5,138.5)  enemy_starts=1  regions=12  intents=1  → E2E REAL PASS
protoss  frames=84  own_start=(142.5,33.5)  enemy_starts=1  regions=12  intents=1  → E2E REAL PASS
zerg     frames=84  own_start=(142.5,33.5)  enemy_starts=1  regions=12  intents=1  → E2E REAL PASS
三族均: semantics: intents_recorded=1 orders_matched=1 target_violations=0 unmatched=0

worker-rush 目标场景: frames=113 attack_targets_checked=54
          semantics: intents_recorded=54 orders_matched=54 target_violations=0 unmatched=0
          closest attack target=(142.5,33.5) distance=0.00  → E2E WORKER-RUSH TARGET PASS
```

各数字证明了什么（避免过度解读）：

- `orders_matched=N` 且 `unmatched=0`：**这是真机的核心证据**——被点名的己方单位确实收到了匹配 ability 的命令，
  且 SC2 回报的 `order.target_point` 与我们请求的目标距离 ≤ 2.0。目标坐标来自游戏而不是我们自己。
- `target_violations=0`：所有目标非空、不是 (0,0)、落在 `playable_area` 内。
- `regions=12`：真实几何推导出 12 个区域（主基地/二矿/敌方二矿/敌方主基地/斜坡/矿区/路口）。
- `distance=0.00`（场景脚本）：ATTACK 目标与"当时可见敌人质心"完全相等。这是**构造性相等**（两者由同一批位置算出），
  只证明目标确实取自真实敌人位置，不能当作独立验证；独立验证是上面那条 `orders_matched`。

### 真机跑出来的一个缺陷（阶段 1b 的错误假设）

第一次真机运行就红了，暴露的是我在阶段 1b 埋的错误假设，**而且离线 fixture 复制了同一个错误假设所以掩盖了它**：

- SC2 的 `start_raw.start_locations` 只含**敌方**可能出生点（burnysc2 正是把它暴露为 `enemy_start_locations`），
  己方出生点是独立字段 `game_info.player_start_location` / `BotAI.start_location`；
- 因此 1v1 天梯图上 bot 只看到 **1** 个出生点。`regions_from_geometry` 却要求 `len(starts) >= 2` 并"取离己方最近的当主基地"
  —— 这只在观察者/回放视角成立。结果 live 下**区域全部构建失败**（`regions=0`，安全降级生效没崩），
  worker_rush 也就没有回退目标，`intents_submitted=0`。

修复：driver 的几何捕获新增 `player_start_location`；`regions_from_geometry` 改为"己方出生点 = `player_start_location`
（缺失时回退己方单位质心），`start_locations` 全部视为敌方出生点，敌方主基地取距己方最远的一个"，并保留观察者形状的兼容路径
（planning API 与旧调用方仍能传入含己方出生点的列表）。**离线 fixture 全部改成真机形状**（1 个敌方出生点 + `player_start_location`），
新增 `test_single_enemy_start_is_enough_because_that_is_what_a_bot_sees` 等 4 个回归用例锁住它。

教训写进纪律：**离线 fixture 必须镜像真机数据形状**，否则测试会把错误假设一起固化——这正是本方案 P2"验证从不崩升级为行为正确"的原因。
