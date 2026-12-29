> **历史快照**（2026-10-18 移入 `docs/history/`）：内容反映当时状态，勿作为现状引用。
> 现状见 [STATUS.md](../STATUS.md)，架构见 [ARCHITECTURE.md](../ARCHITECTURE.md)。

# 006 · 独立审查与修复计划

> 生成：2026-09-08 · 来源：一次独立的外部代码审查（机械扫描 + 两名审查代理 + 门禁实测）
> 基线数据（本次实测，当前工作树 HEAD c690c32）：
> - pytest：**718 passed, 3 skipped, 2 errors**（2 errors = 受限令牌 ACL 环境问题，非代码缺陷）
> - ruff check：通过，但有 3 个"拒绝访问"警告（受脏目录影响）
> - ruff format --check：**panic，exit 101**（被权限异常目录触发，非格式问题）
> - mypy：**2 errors**（core/live_pipeline.py:1120 是真 bug；tests/core/test_no_silent_failures.py:149 是类型问题）
> - 前端：9/9 JS 语法通过；前端/API 测试 67 passed；25 个前端 fetch 端点全部在后端存在；实测服务 26 个 GET 全 200
>
> 结论一句话：主链路质量高于预期（文档驱动 + 机械闸确实有效），但存在 2 个必崩/静默 bug、
> 4 个安全面缺口、一批并发数据竞争，以及工作区卫生问题。文档中"门禁全绿 / 工作树干净"
> 的说法已经过期，修完本轮后需同步更新。

---

## 一、P0 —— 必须最先修（安全 + 运行时必崩/静默坑玩家）

### P0-1 明文 API key（安全，需先做，且要用户动手）
- **位置**：工作区根部的 config.json（未进 git，git 历史里也查无此 key → 尚未泄露）
- **问题**：sk- 开头密钥明文躺在工作区；core/user_config.py 的 save_config 明文写盘、无权限收紧、无原子写。
- **方案**：
  1. 【用户动作】立刻到服务商后台吊销并重新生成 key（这是唯一必须用户自己做的事）；
  2. 运行配置改读环境变量 OPENAI_API_KEY，config.json 中的 api_key 字段保留仅用于本地设置页写入
     （或保存时直接写入用户级环境/凭据库）；
  3. save_config 改为：临时文件 + 原子替换 + 写入后收紧文件权限（Windows 用 icacls，失败记 warning）。
- **验收**：工作区 grep sk- 零命中；save_config 后文件仅当前用户可读写；新增单测断言原子写行为。

### P0-2 research_now 必崩 AttributeError
- **位置**：core/live_pipeline.py:1120 —— self.catalog.get(upgrade_ref)
- **问题**：GameCatalog 无 .get 方法（只有 unit()/building()/upgrade()/resolve()）。
  玩家在真机上发出"研究"且科技条件满足（research_intents 非空）时必抛 AttributeError → 500/无回复。
  mypy 已报 attr-defined，但当前门禁没人看。
- **方案**：改为 self.catalog.upgrade(upgrade_ref)。
- **验收**：新增离线用例构造非空 research_intents 走到 display 行；mypy 该文件零错误。

### P0-3 排队数量被去重吞掉
- **位置**：core/live_pipeline.py:1157-1160 _enqueue_macro 去重键 (command, type_ref) 不含 count；
  影响 L710-712 / L840-842 / L857-858 / L942-943 的 for _ in range(n) 排队。
- **问题**：玩家说"造 3 座兵营"，一帧只出 1 座时其余 2 座排队——实际只入队 1 条（同键去重），
  与回复"另外 2 座已排队"矛盾。这是上一轮修过的"数量被吞"病在队列层的复发。
- **方案**：去重键纳入 count（缺省按 1 归一）；或 _pending_macro 改为"命令 + 累计计数"结构，
  入队时累加、执行时按 count 展开。
- **验收**：新增用例：同一 (command, type_ref) 不同 count 排队后，执行次数 == count 之和。

### P0-4 本机 API 跨站攻击面（CSRF）
- **位置**：api/app.py 的 /api/game/stop（L931 附近）与 /api/plan/rollback（L747 附近）——
  无请求体的 POST，属"简单请求"，浏览器不会预检；run.py 绑定 127.0.0.1 但全 API 无鉴权。
- **问题**：玩家开着驾驶舱时访问任意恶意网页，对方可用 form/no-cors fetch 停掉对局或触发撤退。
  其余 JSON POST 有预检保护，风险集中在这两处 + 本地任意进程全控。
- **方案**（按性价比排序）：
  1. 全局中间件校验 Origin / 其缺失时的 Host 白名单（127.0.0.1 / localhost / 同端口）；
  2. 所有状态变更端点强制 JSON body（给 stop/rollback 加 pydantic body，哪怕空对象）；
  3. 可选：启动时生成随机 token，前端从 /api/health 取 nonce 带上。
- **验收**：伪造 Origin: http://evil.example 的 POST 一律 403；现有前端工具仍全通。

### P0-5 前端存储型 XSS
- **位置**：browser/static/state.js L490-522（instance_id/active_step）、L526-536（group_id）、
  L552-558（事件名进 title 属性）、L606-609（last_exit.reason/observed_events/last_actions）；
  browser/static/planning.js L95-104（LLM 生成的 rationale_zh / label_zh / region_id / reason 裸插 innerHTML）。
- **问题**：instance_id/group_id 可经 /api/flow/patch、/api/tactics/apply 由玩家任意指定，LLM 输出也流入；
  escapeHtml 已存在于 state.js:33 但只用了 2 处。
- **方案**：所有动态文本统一过 escapeHtml；属性值先转义引号；后端对 id 字段加
  ^[A-Za-z0-9_-]{1,64}$ 白名单校验（双保险）；响应加 CSP 头。
- **验收**：新增前端 AST 测试（断言每个 innerHTML = 的动态片段都经过 escapeHtml 或纯常量）；
  手工用例：战术名含 <img src=x onerror=alert(1)> 提交后页面无弹窗。

### P0-6 打包漏包 planning/tactics/view
- **位置**：pyproject.toml 的 [tool.setuptools] packages.find.include 缺 planning*、tactics*、view*。
- **问题**：实测离开项目目录后 import planning → ModuleNotFoundError；CI 的 ui-sim job
  （pip install -e 后 uvicorn api.app:app）会启动失败。当前能跑全靠 run.py 手动 sys.path.insert。
- **方案**：include 列表补全三个包（对照 tests/architecture/test_imports.py 的 INTERNAL_PACKAGES 清单逐一核对，
  并补一条架构测试：pyproject 的 include 必须覆盖 INTERNAL_PACKAGES）。
- **验收**：pip install -e . 后在项目目录之外 python -c "import planning, tactics, view" 成功。

---

## 二、P1 —— 并发正确性与健壮性

### P1-1 双锁不一致的数据竞争
- **位置**：core/live_pipeline.py：history 在 L336-339 于 _mutex 下写、L1258-1260 于 _lock 下读；
  latest_projection 在 L497 于 _mutex 下写、L1262-1264 于 _lock 下读。
- **方案**：读侧也拿 _mutex（或统一为一把锁）。on_raw_state 是热点路径，读侧拷贝即可，不必持锁序列化。
- **验收**：代码评审确认读写锁一致；加注释声明契约。

### P1-2 last_apply_errors 跨线程裸读写
- **位置**：driver/real_game_port.py:810-811（游戏线程 append）与 core/live_pipeline.py
  的 apply_errors provider（API 线程 list() 读）。
- **方案**：改为锁内拷贝快照返回，或 deque + 锁。
- **验收**：压力用例（模拟高频帧 + 并发 /api/health 轮询）不崩、不丢。

### P1-3 list_custom_strategies 无锁遍历 dict
- **位置**：core/live_pipeline.py:1228 遍历 self._custom_strategies，L1180 持锁写。
- **方案**：方法加 @_synchronized 或拷贝 dict 后遍历。
- **验收**：并发 apply_strategy + list_custom_strategies 压测无 dict changed size during iteration。

### P1-4 _known_by_tag 无界增长
- **位置**：driver/real_game_port.py:100/151/172/235 每帧写入，单位死亡（L163-166）不删除。
- **方案**：死亡/离开视野时 del；或按 tag 生命周期与 unit_ref 一起清理。
- **验收**：长局内存曲线平稳；加"死亡单位清理"单测。

### P1-5 /api/flow/patch 零校验
- **位置**：api/app.py:907 直接接受任意 dict 转 apply_patch。
- **方案**：定义 pydantic 请求模型（op 枚举 + strategy_ref/id 白名单正则 + 数值范围）。
- **验收**：非法 op/超长 id/负值 → 422 且不触达执行层。

### P1-6 service 模式进程回收
- **位置**：core/game_service.py:249-257 terminate 后 join 超时不补刀；子进程结束后 _process
  未 join/close（L205-247），靠下次 start 兜底。
- **方案**：join 超时后二次 kill + wait；finished 回调里显式回收；退出时统一清理。
- **验收**：重复 start/stop 循环 20 次无僵尸进程（tasklist 核对）。

### P1-7 接管单位死亡后状态泄漏
- **位置**：core/live_pipeline.py:358-359 _user_takeover_origin/_since 对死亡单位永不 pop。
- **方案**：单位从 pool 消失时同步清理两份 map。
- **验收**：快照回放用例：接管 → 单位阵亡 → 两份 dict 不再含该 ref。

### P1-8 小修合集
- core/live_pipeline.py:299 zip(strict=False) → strict=True（不一致要炸出来）；
- runtime/executor.py:37/349 edge_iterations reload 时复位、L343/L350 的 >=/ > 对齐；
- flow/atoms.py:272-277 arrived 的 radius 为 None 时守卫；L319-320 has_building 的 ready 参数接 eval_predicate；
- driver/real_game_port.py:440-453 zerg 训练无幼虫时补 apply_error 上报（沉默失败）；L864 自身 race 非法 KeyError 友好化；
- agent/skills.py:126-139 parse_count 支持"十一/二十"类中文数字、修 十=10 边界；
- run.py:120 os._exit(0) 改优雅关闭（flush 日志、回收子进程）。
- **验收**：每项配一个最小回归测试；全量 pytest 保持 718+。

---

## 三、P2 —— 工程一致性与门禁恢复

### P2-1 requirements-dev.txt 与 pyproject 脱节
- **现状**：requirements-dev.txt 仅 3 行，缺 ruff/mypy/pre-commit/fastapi/uvicorn/httpx/pydantic 等。
- **方案**：删除该文件，README 指向 pip install -e ".[dev,api,driver,hud]"（pyproject 为唯一来源）。

### P2-2 .gitignore 补漏
- **方案**：加 .pytest-tmp2/、.arch-check-*/、.coverage、htmlcov/。

### P2-3 mypy 清零并锁进门禁
- **现状**：2 errors（P0-2 修完剩 tests/core/test_no_silent_failures.py:149 的 sorted 类型变量）。
- **方案**：修完 P0-2 后处理测试文件类型问题；verify_clean_env.ps1 已在门禁内，每次必跑。

### P2-4 文档基线数字更新
- **位置**：进度日志.md、AUDIT.md、README.md 中的 659/569 passed、"mypy 全绿"、"工作树干净"。
- **方案**：P0 修完并重跑门禁后，用实测数字替换；"工作树干净"改为列出已知脏目录及清理状态。

### P2-5 LLM 默认模型与 base_url 联动
- **位置**：agent/llm.py 默认 gpt-4o-mini；玩家只填 DeepSeek base_url 不填模型名时请求 404 且静默降级。
- **方案**：base_url 含 deepseek 时默认 deepseek-chat（或设置页 model 必填校验 + 明确提示）。

---

## 四、环境与卫生清理（工作区）

### H-1 .tmp-edge / .tmp-edge4 / .tmp-edge5（约 330 MB、2000+ 文件）
- **问题**：Edge 浏览器 profile 完整副本，含 Cookie、Login Data、History、Web Data 等**隐私数据库**，
  且不在任何版本控制里。推测是某次浏览器级验证的 user-data-dir 残留。
- **方案**：【用户确认后】整体删除。以后跑浏览器验证，user-data-dir 一律放 %TEMP% 且脚本结束时清理。

### H-2 根目录 20+ 游离文件
- **清单**：llm_*_probe.py、morph_probe.py、morph_truth.py、catalog_vs_sc2.py、building_names.py、
  unit_coverage_audit.py、catalog_refs.py、catalog_requires.py、ability_candidates.py、silent_scan.py、
  audit_docstrings.py、commit_audit.py（与 tools/commit_audit.py 已漂移）、Battle.net-Setup-CN.exe、
  sc2_agent_next.zip、暴雪战网.lnk、若干与项目无关的 md/图。
- **方案**：一次性归档到 archive/（不入库）或删除；仍在用的探针脚本迁入 tools/ 并加说明头。

### H-3 权限异常目录
- **清单**：sc2_agent_next/.arch-check-*、.pytest-tmp2/（git status 报 Permission denied；ruff format 被它们触发 panic）。
- **方案**：用管理员 PowerShell 删除（受限令牌下删不掉，必须正常令牌）；随后 P2-2 的 .gitignore 兜底。

---

## 五、前端可用性验证结论（本次实测，2026-09-08）

| 检查 | 结果 |
|---|---|
| node --check 9 个 JS | 通过 9/9 |
| HTML 引用的静态资源 | 全部存在（/static 挂载正常） |
| 前端 fetch 的 25 个 API 路径 vs 后端路由 | 全部存在，无缺失 |
| 前端/API pytest | 67 passed（1 error 为环境 ACL） |
| 真实启动 uvicorn 后 26 个 GET 端点 | 全部 200，JSON 结构与前端期望字段一致 |
| app.js ES module 导入图 | 7 个 import 全部存在 |
| 浏览器级渲染（console 错误/视觉） | 本沙箱无法做（Edge 在受限令牌下 mojo FATAL，与 burnysc2 同因）。项目已有 tools/ui_human_sim.py --visual，需在正常令牌下跑 |

**结论：前端功能上可用**（语法、资源、端点契约、静态结构全部健康）。真正的风险不在"能不能用"，
而在安全面（P0-4 CSRF、P0-5 XSS）和"无 LLM key 时静默降级为关键词匹配"的能力边界（已在 UI 标注）。
复跑命令（正常令牌）：
    powershell -ExecutionPolicy Bypass -File scripts/verify_clean_env.ps1
    python main.py ui-sim --base-url http://127.0.0.1:8000 --visual

---

## 六、执行顺序与依赖

1. **用户动作**：吊销/轮换 API key（P0-1 第 1 步）——先做，与代码无关。
2. **P0-2 → P0-3**：两个运行时 bug，各十几行，单测驱动，先修先验。
3. **P0-6**：一行配置 + 一条架构测试，顺带让 CI 逻辑成立。
4. **P0-4 → P0-5**：安全面，一起做（中间件 + 前端统一转义 + id 白名单一次收口）。
5. **P0-1 剩余**（save_config 原子写）与 **P2-5** 可并入设置页改动。
6. **P1-1 ~ P1-8**：按文件聚合改（live_pipeline 一批、real_game_port 一批、executor/atoms 一批），
   每批跑对应测试目录。
7. **H-1 ~ H-3**：随时可做，建议放在 P0 之后（清理脏目录能同时解除 ruff format panic）。
8. **P2-1 ~ P2-4**：最后收口——依赖清单收敛、gitignore、mypy 清零、文档数字刷新。

## 七、验证门禁（每一批完成后的固定动作）

    cd sc2_agent_next
    .venv/Scripts/python -m pytest -q          # 目标：718+ passed，0 failed（环境性 2 errors 除外）
    .venv/Scripts/python -m ruff check .
    .venv/Scripts/python -m ruff format --check .   # H-3 清理后应不再 panic
    .venv/Scripts/python -m mypy .                   # 目标：0 errors
    node --check browser/static/app.js              # 前端改动后必跑

新增机械闸建议（防复发）：
- pyproject include 覆盖 INTERNAL_PACKAGES 的架构测试（P0-6）；
- _enqueue_macro 数量守恒单测（P0-3）；
- innerHTML 必须过 escapeHtml 的 AST 前端测试（P0-5）；
- 变更端点 Origin 校验的契约测试（P0-4）。

---

## 八、执行记录（2026-09-08 收口，逐条落地位置）

### P0 —— 全部完成

| 条目 | 落地 | 验收 |
|---|---|---|
| P0-1 | `core/user_config.py`：`_atomic_write_text`（同目录临时文件 + `os.replace`）；密钥迁到 `%LOCALAPPDATA%\sc2_agent_next\credentials.json` 并 `icacls` 收紧（受限令牌下失败只记 warning）；`config.json` 不再落密钥，工作区那份已清空 | `tests/core/test_user_config.py` 7 条；`sk-` 全仓零命中 |
| P0-2 | `core/live_pipeline.py` → `self.catalog.upgrade(upgrade_ref)` | `tests/offline/test_review_006.py` 3 条；mypy 该文件 0 error |
| P0-3 | **方案一实测无效**：入队 payload 本身不带数量，去重键加 count 仍塌成 1 条（对比实验：两种实现都只剩 1 次）。改为**累加计数** `core/macro_queue.py`：同键合并求和、超 `MACRO_COUNT_CAP` 分帧消费、执行失败保留全量 | `tests/core/test_macro_queue.py` 7 条 + 端到端 3 条 |
| P0-4 | 新增 `api/security.py`：状态变更强制 JSON body + Origin/Host 校验；两个无 body 端点改收 JSON body，`planning.js` 同步 | `tests/api/test_csrf_guard.py` 8 条；真机 uvicorn 实测：伪造 Origin 403、无 body 403、同源 200 |
| P0-5 | `state.js`/`planning.js` 动态插值全量转义（含 class/title 属性与分支图 `renderFlowGraph`，后者原计划未列出）；CSP + nosniff + Referrer-Policy；`api/schemas.py` 白名单校验 instance_id/group_id/order | `tests/frontend/render.test.mjs`（**行为**断言，实测抓到 `class="status status-" onmouseover="alert(1)"`）+ `tests/api/test_input_validation.py` 6 条 |
| P0-6 | `pyproject.toml` 补 `tactics*/planning*/view*`；**新增 `browser.static` package-data**（原计划漏项：无此声明 wheel 里没有整个前端） | `tests/architecture/test_packaging.py` 3 条 |

### P1 —— 全部完成；两项判定为非缺陷

- **P1-1**：`history` 写入与 `latest_projection` 发布统一进 `with self._lock`；`history_provider` 返回列表拷贝。验收：`tests/runtime/test_publish_lock.py` 用记录型锁 + 间谍容器在真实帧里断言"写入时持锁"。
- **P1-2**：降级为 P2（CPython 下 `list()` 拷贝不会崩），未改代码。
- **P1-3**：`list_custom_strategies` 加 `@_synchronized`，并登记进 hygiene 同步入口清单。
- **P1-4**：`_forget_unit_tag` 在 `on_unit_destroyed` 里 pop；三处写入走 `_remember_unit_tag`。验收：`tests/driver/test_tag_memory.py` 8 条（含源码级闸）。
- **P1-5**：与 P0-5 一并落地（`api/schemas.py`）。
- **P1-6**：`stop_game` join 超时后 `kill()` + 再 join，`_reap_process()` 做 `join(0)`+`close()` 并清空句柄。验收：`tests/core/test_service_reaping.py` 3 条（假 process；真机受 ACL 限制仍 skip）。
- **P1-7**：`_prune_takeover_maps()` 在 `sync_from_state` 后清理，配 `UnitPool.known_refs()`。验收：`tests/runtime/test_publish_lock.py` 2 条。
- **P1-8**：`zip(strict=True)`、`arrived` 半径缺失返回 False、`has_building` 的 ready 走 `eval_predicate`、`parse_count` 支持十一/二十/二十三、虫族无幼虫补 apply_error、种族名报可读 ValueError、`run.py` 改 SIGINT 优雅退出（原 `os._exit` 会孤儿化子进程）。验收：`tests/flow/test_atom_guards.py`、`tests/agent/test_parse_count.py`、`tests/tools/test_shutdown_path.py`。
- **未改并说明**：`runtime/executor.py` 的 `edge_iterations` 复位与 `>=/>` 对齐——按 `docs/spec/002` 与 ADR-0021，两处都实现"最多 N 次"（自增位置不同才用不同运算符），不是缺陷。

### P2 —— 全部完成

P2-1 删除 `requirements-dev.txt`；P2-2 `.gitignore` 补 `.pytest-tmp2/`、`.arch-check-*/`、`.coverage`、`htmlcov/`、`.pytest-user-config/`；P2-3 清掉最后一条 mypy 错误 → **0 error / 246 源文件**；P2-4 `进度日志.md`/`AUDIT.md` 基线数字与"工作树干净"已按实测刷新；P2-5 `agent/llm.py` base_url 含 deepseek 时默认 `deepseek-chat`。

### H —— 部分完成

| 项 | 状态 |
|---|---|
| H-1 | **全部删除**。`.tmp-edge`、`.tmp-edge4`、`.tmp-edge5`、`.tmp-e2e` 均已清除。`.tmp-edge5` 的持有者是 2026-09-02 00:50 启动、连续跑了 6 天的**无头 Edge 实例**（`--headless=new`，PID 13064 及其 10 个子进程）；结束该实例后 140 文件 → 1 文件；最后一个语言模型 `model.ftz` 已无锁但 PowerShell `Remove-Item` 仍删不掉，改用 `[System.IO.File]::Delete` + `[System.IO.Directory]::Delete` 清空。复扫确认 Cookies / Login Data / History / Web Data / Preferences / Bookmarks **一个不剩**。 |
| H-2 | 22 个游离文件已归档到 `archive/`（不入库）；研究笔记、`进度日志.md`、根 `README.md`、`restore-archived-windows.ps1` 保留 |
| H-3 | `.arch-check-*`、`.pytest-tmp2` 已删除；`ruff format --check .` 全仓恢复（318 files） |

### 门禁（收口实测，2026-09-08）

```
pytest        790 passed, 0 failed, 3 skipped（2 个 tmp_path ACL 环境 error，非代码缺陷）
mypy          Success: no issues found in 246 source files
ruff check    All checks passed!
ruff format --check .   318 files already formatted
node --check  9/9
架构闸        16 条全过（含新增打包闸、发布锁契约）
```

新增测试 72 条（基线 718 → 790）；新增模块 4 个：`core/macro_queue.py`、`api/security.py`、`api/audit.py`、`api/schemas.py`。

### 真机与浏览器复验（2026-09-10）

> 关键前提：**本机 SC2 与无头 Edge 都需要完整访问权限才能启动**——受限令牌下 SC2 带着完整启动参数会
> 立刻退出、端口不监听、临时目录为空、事件日志无崩溃记录（与文档里"Edge mojo FATAL，与 burnysc2 同因"
> 一致）。用带完整权限的终端跑即通过，所以这不是代码缺陷。

| 验证 | 命令 | 结果 | 证据 |
|---|---|---|---|
| 真机 E2E（主链路） | `main.py e2e 15 --strategy-ref worker_rush --race terran` | **E2E REAL PASS**：frames=84、flow/projection/geometry 三路都见到、intents_recorded=1、orders_matched=1、target_violations=0 | `artifacts/e2e-real-2026-09-10.log` |
| 真机 E2E（研究链路，覆盖 P0-2） | `main.py e2e-research 25` | **E2E RESEARCH PASS** | `artifacts/e2e-research-2026-09-10.log` |
| 浏览器级（CSP / 前端渲染） | 无头 Edge `--dump-dom` 加载真实服务 | DOM 19930 字节，`minerals=500 vespene=100 supply=12/20` 说明 JS 与 `/api/state` 拉取都跑通；console **无 CSP 违规、无未捕获 JS 错误**；实测响应头与本实现一致 | `artifacts/cockpit-dom-2026-09-10.html`、`artifacts/cockpit-console-2026-09-10.log` |

这三条同时覆盖了本轮改动最危险的部分：`core/projection.py`（投影发布）、`runtime/takeover.py`（接管账本）、
宏命令分发重构、以及 CSP + 前端转义。**仍未覆盖**：`ui-sim --visual` 的点击级交互（本机没有 playwright，
装它需要网络），以及长局下的 macro 队列与 history 抽稀（20 分钟量级）。
