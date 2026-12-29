# 已知边界 / 上轮失败教训

> 人维护：`tools/gen_status.py` 会把本文件原样并入 `docs/STATUS.md`。
> 只写"确实知道但不打算现在修"的边界，以及上轮踩过的坑；修掉一条删一条。

- 投影只推演自动运营的造工/补给/气矿三项固定政策，未包含完整造兵、科技与扩张计划，曲线仍偏乐观（ADR-0036 明确取舍）。关闭自动运营时不添加新订单，只外推当前快照与已有生产。
- 地图区域由真实出生点/气矿/高度/pathing 近似推导，1v1 可用，多敌/特殊图会退化。
- 事件归因是启发式：飞弹/溅射/DoT 当帧可能取不到攻击者；看不见的击杀不可知。
- 真机 E2E 需要正常令牌与 SC2；HEAD 上的证据需按 `artifacts/` 手工留存（未入库）。
- 本机旧 Python 直启/受限上下文曾出现 `536936448 (0x20010000)` 启动退出；本轮已验证固定 Medium PowerShell 先启动客户端、受控子 TEMP/TMP、自有 PID 监听/清理，再由 `tools/run_with_external_sc2.py` 连接的路径。启动上下文是已观察因素，不把旧结果外推为“Python 永远不能启动 SC2”或历史唯一根因。
- 本机受限令牌下曾出现 multiprocessing/temp ACL 假失败；结果以 `scripts/verify_clean_env.ps1` 为准。
- 上轮教训：历史审计（`docs/history/AUDIT.md`）的 macro fixture 里每个工人永远空闲——**断言了一个不存在的世界**；真实快照夹具才是有效证据。
- 自动运营只对当前快照可见的候选做供给优先、在途过滤与批次预算；命令提交后的跨帧短窗口、取消确认与超时重试仍无统一账本（T20 范围，未声称解决）。
- `CommandService` / `StrategyAdmin` 的显式宿主 Protocol（core/service_context.py）是类型边界第一步；LivePipeline 仍持有锁与运行时耦合，未完成职责拆分（T24/T25）。
- 模块预算棘轮工具（tools/check_budget_ratchet.py）只比较调用方显式指定的单一 Git 基线，不替代逐提交棘轮；无 .git 的源码包不执行该比较（T28）。
- 干净环境门禁锁定的组合是 Windows CPython 3.12 + `requirements/constraints-win-py312.txt`；其它 Python 版本/平台未锁定、也未声称经过同等验证（T26/T26A）。

## 目标更新20局与接管闭环（2026-10-26，功能有进展，胜率无增益证据）

- 冻结 `7f35b205222f825340b036a39193094c0b568c3f`，AcropolisLE/EasyZerg/900游戏秒/无debug，两种目标规则各10局、配对种子5011–5020交错运行。两组均9胜1平、胜局耗时中位数641.25秒，Wilson95%区间均59.6%–98.2%；各1局意外整队停止、4条原生拒绝全留主表。单条件10/组不证明稳定胜率提升或非劣性，未进入可选8场压力扩大。
- 新兵实际进入后续进攻波次。5016旧规则末段约95.36秒聚在旧目标空转（超30秒部分65.36），新规则823.93秒发令换目标、824.29秒原生ATTACK、871.43秒多数前线到达且附近敌人HP下降，仍平局。目标更新只按当前/近期已见敌情和既有地标做有界搜索；未知不当清场，有敌建筑/受伤/回防时不抢切目标，未实现全面侦察、扩张或更复杂规划。
- 两组5015都在518.214秒误判同一2.504短航点。20局后独立 `f0fb2e61913c71d771ddb2cebff8e481064d55f4` 窄兼容修复，两场自然功能复验为Victory714.82/Tie899.8，均无意外停止/原生拒绝，其中实际重现旧短航点。两场不回填20局；相同形状玩家操作仍可能不可区分，既有319/208等动态施工残余不因此解决。
- 按用户明确选择，`1bebb94fe7882703a1e6c6684348b04943e3937f` 将单兵接管改为只交还该兵、通知unit_taken_over，其余部队继续；全部交还时等补兵，存活离组不算阵亡；只有明确取消才user_cancel并终止，取消后不自动重启。独立45秒调试步兵功能场实际见单兵MOVE交还、至少7兵后续原生ATTACK、明确取消后DONE至结束；非人工鼠标证明、不计自然胜率。5/8秒归还和宏保护未改，不宣称所有权推断精准。
- refresh-05遇系统低功耗暂停：WindowsEvent1只读记录本地01:00睡眠、08:48唤醒，墙钟长间隔只推进11.43游戏秒；全局保留该局，不声称算法耗时8小时或墙钟性能对等。分析曾修正前线接触范围和中断后计时重启，旧分析/代码保留、12项分析断言通过；原始轨迹、结果与阈值未改。
- 三批源码与结果严格分开；最新源码没有完整20局性能验收。报告及原件：`artifacts/objective-cycle-20261026-001724/REPORT.md`、`artifacts/objective-cycle-20261026-001724/analysis.json`、`artifacts/objective-cycle-20261026-001724/goal-activity.json`、`artifacts/objective-cycle-20261026-001724/precision-recheck/REPORT.md`、`artifacts/objective-cycle-20261026-001724/handoff-control/REPORT.md`。所有旧T32/E2与旧失败维持原身份，整体可靠性仍待复核。

## 前向补兵会合（2026-10-27，窄机制验证与边界）

- 最终产品`0a78f2eef9d2775788a272756727e559a2436f82`：安全窗口内由8–16名当前free步兵前往固定会合点；到当前前线中心12格内才按原容量纳入主组，途中不冒充前线战力。保留真实劣势/重伤/回防与补兵自身遇险召回、玩家单兵接管、取消和暂停的兵权保护。小队5秒重申、45秒批间隔、90秒前向上限，不新增策略引擎、不提高模块预算（pipeline628/630、helper168行）。
- 首版2ea4b7e两场均Victory，但5017未会合，按NOT_COVERED保留；两批补兵在主力仍有83%–91%生命、局部约5倍优势时，因一名主力轻伤被叫回。封存首轮后仅删这条过严条件，明确追加2场、全任务共4场，不改写原2局预算或首版结果。最终两场：5016 Victory 564.29秒、发出/到达/原生主组攻击24 / 8 / 8；5017 Victory 462.86秒、10 / 10 / 10。覆盖判定、召回与全部未会合ref见报告，不凭获胜冲销未覆盖。
- 当前观察没有小队指令使用user/其它组实体或远程提前纳入前线的违规，原生拒绝分别0/0，本地预检24/30；仍有接管推断残余，未强行归还兵权。同5016对直接旧680.54秒差-116.25秒，但更早源码曾有520.71秒；不同源码/少数种子不证明稳定胜率或提速，不并入旧20局、不自动进入8场压力扩大。
- 37项新增回归、正式1673 passed/1 skipped与mypy357 files/0 errors通过；最终状态由真实生成器填写。报告`artifacts/forward-rendezvous-20261027-125949/REPORT.md`与汇总`artifacts/forward-rendezvous-20261027-125949/final-analysis.json`保留四场及全部出生/未入组/晚到兵。路径、兵力评分、同形输入和命令窗口仍有原边界，原T32/E2不改判。

## 后备步兵原地订单与补兵接入（2026-10-27，功能修复，未证明更快取胜）

- `66753217f76840f623e6c6dbd3edc069666097f5`只在当前free的Marine/Marauder、无注册预期时，接受单条结构化MOVE且目标坐标精确等于当前位置、无target_tag的无位移订单；不扩大通用MOVE容差。任何非零移动（含1/4096）、STOP/HOLD、混合队列、原注册目标、已有flow/user单位、工人及其它种族仍保守处理。同点玩家点击或仅观察到完成端点的输入仍不可区分，不宣称精准归因。
- 旧114条步兵受影响记录里，110条精确原地MOVE，另1条真实5.22单位移动、3条混合队列均保留；旧精确pre-apply池账本缺失，离线夹具明确是free/无预期条件重放，不追补历史池身份。采样集结保护暴露27.86是“单位·秒”，不是整波延误27.86秒。原长时间后备等待多数发生在正常进攻期，不一概判错。
- 新增26例，先4失败/22通过后全绿，完整1636 passed/1 skipped、类型354 files/0 errors。唯一一场预先登记的5016自然功能复验真实观察37个free/无预期的原地订单实体保留可用，之后37个均加入主组、收到Flow攻击并出现原生ATTACK；附近敌HP下降另列，不能归为每兵伤害。旧检测器针对相同输入的离线反事实均会交还，不冒充旧原生对局重跑。
- 两局到310秒的采样世界/实际提交动作一致；318.04秒第二波由26/28变成28/28，出发时刻没有提前。两名旧局直到结束仍未入组的同ref新兵，本局311.07秒入组、318.21秒收到攻击、319.11秒采样到原生ATTACK。集结采样保护暴露27.86→0；新上下文仍有marine1/SCV5次，已user实体的重复检测不计作新增租约。
- **本局Victory680.54秒，比此前同种子520.71秒慢159.82秒**，原生拒绝0、本地预检32；不把功能通过写成作战效率或胜率提升，不回填旧20局、不自动扩大8场。534.46秒前线26/总兵50、局部敌战力0时仍因regroup_reinforcements整队回家，591.25秒集结、599.29秒再出发；这一段56.79秒回程是下一候选，不把全部胜利耗时差归因于此。本轮未改该决策、未再开局。
- 报告与原件：`artifacts/reserve-handoff-20261027-115136/REPORT.md`、`artifacts/reserve-handoff-20261027-115136/native-analysis.json`及最终清单。原T32/E2按各自版本合同保留；同形输入、未观察命令窗口与完整生命周期账本仍未解决。

## 可见旧位置记忆核对修复（2026-10-26，离线通过与单场功能见证）

- `0378963cea4f4c85306e9d20c78b6c5184469556`已修复：当前ref缺席且旧位置周围8格圆域每格界内并当前可见，才撤销该位置记忆；当前实体、迷雾、缺层、单格视野、非法/越界坐标不能被当作空区。保留20秒未知记忆、10秒可见确认和20秒未知探测，受伤重计时/回防/明确取消/租约不变；不发击杀事件，不证明敌人死亡或全图清空。
- 新增22例先10失败/12通过后全绿；定向134 passed，全量1610 passed/1 skipped，类型353 files/0 errors。复用诊断6组真实接口合成序列，仅“刚见敌人后原位置全可见但已无对应实体”等待30.1786→10.1786秒，其它5组逐调用相同。旧诊断本身保持历史身份，未追补旧局视野。
- 唯一一场自然功能复验：固定旧平局请求种子5016、同地图/难度/出生方向/无debug，Victory520.71游戏秒；70条真实失效记录（目标附近60条）逐格视野/当前缺席/年龄核对全通过，原生动作拒绝0、预检28，程序/清理正常。该局目标未变化、未直接覆盖旧后期搜索窗口，不把胜利当作搜索延迟或胜率收益的原生因果证明，不加入旧20局、不扩大8场、不升级T32/E2。
- 仍有108条接管推断上下文，83/31/3次marine/marauder/SCV受影响记录、唯一ref30/7/1；无人工脚本操控，不当作确认玩家接管。前一采样前线成员命中0只作代理，不代替精确租约。可能影响后备兵，保留原上下文，未借此次获胜宣称整体误判或可靠性通过。位置核对尚不包含完整隐身/埋地检测模型。
- 报告和原件：`artifacts/visible-memory-20261026-205913/REPORT.md`、`artifacts/visible-memory-20261026-205913/mechanism-comparison.json`、`artifacts/visible-memory-20261026-205913/native-analysis.json`。以下诊断段落保留修复前结论；旧统计、失败、封存文件和E2身份均不改。

## 平局中的搜索等待与沿途战斗诊断（2026-10-26，仅离线）

- 只读筛查此前20局：两个平局是同一配对种子5016，另读同种子后续源码复验，不当3个独立样本。746.07秒到旧目标、823.93秒换目标，约77.86秒采样状态中41.79秒为敌情记忆拦截，29.64秒为三段被新敌情打断的可见空区确认；不把全部守护时间判为无效。原始完整视野与亚秒级dwell未保存，不能精确重放隐藏计时。
- **纠正转场解释**：823.93秒新命令后830.36秒已攻击途中(31.5,113.5)的真实敌HATCHERY，原生首订单和87条HP下降相互对齐，持续至848.57秒；867.14秒已接触下一处敌军。871.43秒只是多数前线进入新目标18格，不是首次重新接敌。47.50秒包含途中战斗，87.15格采样路径相对39.07格直线的差异不足以证明寻路差。899.82秒敌LAIR仍余约755.20HP，不能外推“早20秒一定胜”。
- 当前与冻结旧策略的6种真实接口合成对照一致：完整可见空区，无旧记录等10.00秒，刚见过的敌人随后不在原位却等30.18秒；先保留20秒旧位置再确认。迷雾消失等40.18秒，当前活敌不换、当前看见移开约10.18秒。优先候选是用可靠当前视野核对旧位置记忆，仍保留迷雾、当前活敌、近期受伤和回防保护；本轮**未修业务、未开新局**，不升级真机结论。
- 报告与逐段证据：`artifacts/search-transit-20261026-203116/REPORT.md`、`artifacts/search-transit-20261026-203116/analysis.json`、`artifacts/search-transit-20261026-203116/policy-mechanisms.json`。旧436项封存文件和三批历史结果保持只读，原胜负/阈值/整体NEEDS_REVIEW不改判。

## 24局收益拆分与补给残余复验（2026-10-24，整体仍待复核）

- 冻结`5cfe0162666b1d47418286fbc771d3aaba4c92f1`完成预定四组×6=24局；同地图/对手/900游戏秒无debug，4101–4106六个区组，原生请求/Python/hash种子实设且出生方向核对，政策组合和实际参数随帧记录。F/P/PT/A分别**1胜5平 / 2胜4平 / 4胜2平 / 3胜3平**，无负/未知；程序/条件/清理24/24。每组6局只作探索，不能宣称稳定胜率或单独规则因果收益。胜局耗时中位数512.7/469.7/530.0/658.0秒，均与各组完整胜平分布同时看。
- 统一150–300秒加权窗口全部完整，积矿组内中位数1586.5/992.7/974.5/935.9，现存步兵11.10/13.48/14.14/13.94。扩产有资源转化信号；原生攻击订单覆盖83.7%/56.1%/91.7%/81.1%，多生产不自动等于参战，原生订单也不等于命中。PT反馈有积极信号，A新增组合无明确增益，不因此堆复杂算法。
- **整体仍NEEDS_REVIEW**：F-02/PT-02/PT-04/A-02共4次意外停止全留主统计；未知原生tag不冒充敌人或玩家输入，未全局放行MOVE/ATTACK。P-04仍有1条319/208补给不可达、PT-05有1条321/208兵营不可达。A的374次预检拒绝未发送原生命令，存在机会成本；完整stderr核对避免被200条显示历史截断少算。
- 补给旧四局专项通过只是当时小样本：扩大24局后重现反例，不能继续概括“彻底解决”。新增`9e3aa3d3b1a6a644b359d54df43c542df06ef12b`采矿工人受阻起步检查，独立4局复验均胜、无人为意外停止、人口上限15→79/55/79/79，但P4104仍一次319/208，**零拒绝门槛未通过**。该工人实际走到施工点附近，不能把起步视为唯一根因；同帧改向新点，未在30秒内复发该失败点，采样上限63→71、随后继续训练证明整体恢复，不证明被拒订单成功。最长资金足够且卡人口采样区间13.9/11.2/18.2/13.4秒；原生失败、预检、恢复分列，不降低门槛改判。
- 未意外停止的PT-01/A-01/A-03/PT-06末120秒大部分兵力停在旧目标附近且估计局部敌力为0，支持下一步离线核对“目标失效更新与有界搜索”；未知不等于可见清场。只是事后瓶颈筛查，尚未改新决策算法或启动阶段4。完整24局及四次停止：`artifacts/ablation-20261024/REPORT.md` / `artifacts/ablation-20261024/incidents.json`；最新4局和恢复：`artifacts/depot-builder-20261024-213657/REPORT.md` / `artifacts/depot-builder-20261024-213657/gate-result.json` / `artifacts/depot-builder-20261024-213657/recovery.json`。所有旧原件/T32/E2身份保持，前述小样本记录保留当时身份，不追改。

## 补给落点专项修复（2026-10-24，四局专项通过）

- 本轮确认并修复两处补给放置边界：实际SC2施工会把半格目标吸附到整数2x2中心（5组原生坐标对），现已在放置/工人标签寻路/提交前统一对齐；另以三个真实失败邻域增加资源/建筑间隙及当前地面单位占用过滤，预留施工空间，飞行单位不误作地面障碍。不移动其他单位，不扩大81候选或重试预算，不声称所有动态阻挡都可预知。
- 原源码诊断1局、网格修复4局和空间修复4局分批保留。前两批失败没有冲销。最后四局冻结4125f1067657d4789f10dc2f0db491df66c1cb51：F01 Tie899.8、A01 Victory457.5、A02 Tie899.8、F02 Victory871.4；**补给原生拒绝0/0/0/0**，30组原生施工坐标与检查点一致，最大人口上限55/87/95/63，程序/清理正常4/4。仅称补给专项小样本通过，不能外推零引擎拒绝保证。
- **整体可靠性仍NEEDS_REVIEW**：F01在218.393秒因未知原生攻击目标触发USER_CANCEL（未放行未知ATTACK）；A02仍有1条321/208兵营不可达和60次未发原生命令的补给预检拦截。保守过滤存在机会成本，原件和人口时间序列全保留；T32控制项与旧E2不改判。
- 按用户当前优先级，在补给专项通过后推进预注册收益拆分，仍将所有策略停止/程序失败/原生拒绝计入主表，不能据此宣称整体可靠性完成或删除异常局。报告与三个批次：`artifacts/depot-resolution-20261024-200852/REPORT.md`、`artifacts/depot-resolution-20261024-200852/clearance/gate-result.json`。

## 阶段1可靠性跟进四局（2026-10-24，部分完成）

- 本批冻结 `e8d0dbd85bbae6999acdb8f14db79fad25d415ac`，仅补上已有真实掠夺者斜向回位的有界识别：已观察注册进攻、1秒内、已知攻击前缀且恰两条队列时，每轴≤2.5；普通MOVE、未知目标、ref/TTL及玩家改派负例保持。真实夹具红灯2 failed/10 passed，修复后相关79项通过；旧adaptive-04目标身份仍未解释，不宣称全部旧停止已修。
- 新四局固定/自适应各2，顺序F/A/A/F：Tie899.8、Victory438.6、Victory450.5、Victory654.5；意外策略终止0/0/0/0，最大人口上限55/71/79/55，程序/清理/环境恢复4/4。上一轮工人unit_tag寻路与停滞退避在本批取得原生见证，29条实际补给提交上下文均使用unit_tag，但提交不等于完工。
- fixed-02仍有**1条SC2补给不可达319/208**：452.679秒拒绝后，458.214秒换落点，481.786秒观察到人口上限47→55，没有重复原生拒绝。另有adaptive-01三次未发原生命令的预检拦截，单列记录。说明有界恢复有效，但正路径查询不保证稍后建造可执行，实际足迹/动态阻挡根因尚无完整见证。
- 开跑前“零原生补给不可达”门槛未通过，阶段1仍 **PARTIAL / NEEDS_REVIEW**；不以3胜1平或恢复正常冲销拒绝，不追加第5局、不执行阶段2，不升级历史T32。报告与完整原件：`artifacts/reliability-followup-20261024-193728/REPORT.md`、`artifacts/reliability-followup-20261024-193728/gate-result.json`、`artifacts/reliability-followup-20261024-193728/depot-recovery.json`。上一轮四局与旧20局保持原判，旧E2不变。

## 阶段1最小可靠性修复与四局复验（2026-10-24，部分完成）

- 当前阶段仍 **NEEDS_REVIEW**。已修复20局中四个停止场景的有界原生驻守/近期回位归因，真实目标、ref、TTL及玩家改派负例保留；未知目标旧场 adaptive-04 未归因，不能放行或宣称已修。新增同帧真实夹具与驱动实际入口回归，未改作战政策。
- 补给站不再在落点搜索失败后盲交原坐标，新增可放置与有界寻路检查、失败退避和原生拒绝的实际落点上下文。此改动不等于完整命令生命周期账本，旧三条拒绝未记录实际落点/寻路回执，不能声称已经还原其全部历史根因。
- 四场自然复验全部使用 `7afd2d31cca6aded80e7c2f4242d1f967c629f9e`：固定01 Tie、adaptive01 Victory、adaptive02 Victory、固定02 Victory。程序/清理完成4/4，但 adaptive01 在679.464秒仍意外 USER_CANCEL，随后胜利不能冲销；掠夺者对已知Hatchery攻击后接约2.711单位MOVE，超出原2.5本地容差，未扩大通用MOVE放行边界。原生身份见证在 `artifacts/reliability-stage1-20261024-180843/smoke-analysis.json`。
- adaptive02有6条SC2补给不可达拒绝，固定01有3次驱动预检拒绝，分别保留。四局最大人口上限为55/95/79/63，说明有实际供给增长，不把提交当完成。复验后仅离线更正寻路起点为工人unit_tag，并将同一停滞工人的原生不可达重试限制为三次、无关建筑变化不重置；**这些最后修正未再真机验证**，没有回溯改判四局结果。
- 四局预算已用完，未追加、未改算法、未执行阶段2。原件、初版/最终源码身份、红绿与最终门禁见 `artifacts/reliability-stage1-20261024-180843/REPORT.md` 和最终清单。旧20局、旧E2及历史T32验收身份不变。四局后离线全绿不意味着本阶段真机已通过。

## 冻结源码20局重复对照（2026-10-24）

- 本批在运行前固定 20 场、两种政策各 10 场；十个两场区组轮换先后次序，源码全程冻结于 `d822d0723366a8f2a8bc6f4615bb7f58803605c7`，未边测边改、未追加场次追逐显著性。条件为 AcropolisLE / Terran vs Easy Zerg RandomBuild / 非实时 / 900 游戏秒上限 / `sustain_push` / 宏开启，无 debug 资源或单位。未固定或记录配对随机种子、未控制出生方向；独立性是统计假设，不是已验证的种子事实。前轮探索 23 场不并入本批。
- 固定规则：**4 胜 / 6 平 / 0 负 / 0 未知**；自适应：**7 胜 / 3 平 / 0 负 / 0 未知**。已观察胜率分别为 40% / 70%，95% Wilson 区间分别为 16.8%–68.7% / 39.7%–89.2%；胜利/未取胜双侧 Fisher p=0.3698。这些数据不足以宣称自适应胜率稳定优于固定规则，且不能外推多地图、多难度。限时未分胜负保留 Tie，不改成 Defeat。
- **胜局**耗时中位数分别为 **745.8 / 478.4 游戏秒**，自适应在本批胜局中约缩短 35.9%。这是条件性积极信号，不能脱离完整胜负分布，也不是配对因果估计；全部胜局时间、范围与出生方向代理分布在报告中保留，不筛选异常局。
- 程序/启动失败 0 场，但固定/自适应分别有 **2 / 3 场策略意外 USER_CANCEL**（`adaptive-04, adaptive-06, fixed-06, adaptive-07, fixed-09`）。这些局仍按真实结果计入主统计，胜利不能冲销意外停止；本批测试没有注入玩家命令，订单归因可靠性仍未完成收口。原始受保护 ref、预期指纹、观测队列、敌人快照见 `artifacts/adaptive-repeat-20261024-152243/incidents.json`；只记录见证，不在批内改变归因规则。
- 固定/自适应原生命令拒绝分别为 **0 / 3 条**，单列保留；319/208 为补给站建造 CouldntReachTarget，不能当作建造成功。程序完成不等于策略健康。仍需先复现并处理意外停止与失败落点；未观察命令窗口、完整生命周期账本、同形玩家输入归因边界均未关闭。
- 原件、预定顺序、全20局帧/订单/summary、方法与逐局异常见 `artifacts/adaptive-repeat-20261024-152243/REPORT.md`、`artifacts/adaptive-repeat-20261024-152243/analysis.json`、`artifacts/adaptive-repeat-20261024-152243/protocol.json` 和最终哈希清单。runner/backend/probe 与前轮封存源逐字节一致，本轮只更新文档。旧 E2 `artifacts/e2-baseline-20261023-225515.json` 是 worker_rush 旧矩阵，身份不改、不作为本批对照；历史 T32 控制项不因本批自然对局自动改判。

## 自适应步兵决策与固定规则对照（2026-10-24）

- 当前 `sustain_push` 沿用既有 Flow 循环，默认 `adaptive=true`：按当前作战组的生命/护盾、基础地面 DPS 与射程估值，已见强敌前先集结，局部敌强我弱时撤回；重损或无损劣势撤退都会提高下一波目标并等待补兵，最多 40 人。后方预备队不冒充前线战力。敌情位置记忆 20 游戏秒，到期为未知而非清场；未见目标只做有界试探，基地受威胁优先回防，另对失败目标加惩罚。
- 经济线仍以 20 工人为目标、单基地；150 秒后按积矿把兵营从 2 扩到最多 6，保持已建产能，枪兵目标在 24–60 间调整。观察到至少两名重甲地面作战单位后，保留 180 秒反重甲生产偏好：采气、生产实际绑定且完工的科技实验室、同时存量至多 8 名掠夺者。全部候选仍走在途过滤、就绪/前置校验与同批资源/ref 账本，玩家接管实体不得被后台改派。新兵在下一次集结时补入，不逐个添油。
- 真实对照最终源码 `b96618bb789b36df6e56dc1f5254ecc6b8b09f37`；同一 AcropolisLE / Terran vs Easy Zerg RandomBuild / 非实时 / 900 游戏秒上限，唯一政策开关为 `adaptive`。末轮固定规则结果：Victory=1；末轮自适应结果：Victory=1。末轮两局均无意外策略退出，原生命令拒绝合计 0 条（原始字段在比较文件保留，不用程序 exit 0 冲销）。独立原生 AI 随机性不是配对种子，样本很小，不能宣称胜率显著提高或已覆盖多难度、多地图。
- 固定/自适应每局累计观察步兵数分别 42 与 54，死亡数分别 18 与 6；这些是整局总数，胜局较早结束，不作为无条件的交换比结论。统一 180–420 秒采样窗口内积矿中位数的跨局中位值分别为 2480 / 930。新掠夺者参战命令覆盖为 0；仅造出而未参战的后方预备队不算进攻覆盖。
- 混编参战单独有实测见证：前轮同一决策政策、归因源码 `b8c0d8064fecbee937f365bfc9f11b416d9adf37` 的 Easy 场累计观察 67 名步兵，65 名获前进作战命令，9 名掠夺者均有原生攻击订单（其中 1 名有 HP 下降），完成四波并 Victory；不是只凭提交 Intent 宣称参战。另一个 Medium 压力场 Victory，8 名掠夺者中 7 名有原生攻击订单，策略未意外退出，执行拒绝 0。两场均在后续长追击归因修正前，决策/生产代码未再改动；此见证不冒充最新源码的同条件配对结果或稳定中等难度胜率。
- 全部 23 场自然对局（含独立 Medium 压力场）、每次源码/政策参数、订单/快照、失败与最终两局结果见 `artifacts/adaptive-battle-20261024-121012/comparison.json` 和 `artifacts/adaptive-battle-20261024-121012/VALIDATION.md`。前五轮短程/长程探索原件完整保留：长程暴露的六次误接管停止已复现为真实 ATTACK→MOVE 回位订单回归，修复后重跑最终两局；旧场次未改判为健康。420 与 900 秒结果分组，不与旧 worker_rush 的 E2 胜率混算。
- 战力只是启发式评分，原生基础武器数据不含精确升级修正，未建模护甲/伤害加成/溅射/技能/地形或完整空地克制；旧快照缺武器资料时用显式成本近似，未知类型不当免费或零威胁。尚无完整侦察、治疗、扩张、撤退路径优化和通用多兵种策略。原生订单归因仍有界：已知敌人追击后的回位需严格匹配原目标，途中原地避让按本地 2.5 单位位移判断；两者都需已知追击前缀，并逐条检查后续命令；同形玩家输入依然可能不可区分。未观察命令窗口/完整生命周期账本和生产投影子集边界保留。

## 前轮固定步兵闭环验证（2026-10-24，当时版本）

- 两个决策缺口已确认：旧 `worker_rush` 的主组会吸收新枪兵，但动作只筛选工人类型，没有给新兵主动进攻命令；旧 20 局有 19 局以 `GROUP_EMPTY` 终止，出现新兵不会自动恢复。新 `sustain_push` 将工人留在经济线，把产兵、成波进攻、重损撤回、集结补兵与再次进攻接入同一持续策略。
- 当时默认 20 工人、两兵营、24 枪兵生产目标；作战组另外容纳最多两名已排队新兵。至少 8 枪兵在坡口集结后出击。进攻/撤退期间后方新兵不逐个添油，回到集结阶段才统一补入。前线人数来自当前作战组，不能拿全世界含后方预备队的总兵数冒充前线人数。
- 最终实际源码 `f7efd44184d9de818c14154bae9e43fbcfd50ec6`，固定 AcropolisLE / Terran vs Easy Zerg RandomBuild / 非实时 / 420 游戏秒上限。连续三局控制链均完整、无意外取消、无执行错误/丢帧异常：natural-24=Tie, natural-25=Tie, natural-26=Tie。普通对局已观察到 `attack 171.8s → retreat 228.4s → regroup 276.6s → attack 284.6s`，下一波实际补入 11 个新 ref；另有 300 秒受损演练，首波出发后一次将该前线波次生命设为 18，无额外资源或单位，完整恢复循环成立。演练不计入普通对战胜率。
- 证据根 `artifacts/battle-cycle-20261024-0057/`，`artifacts/battle-cycle-20261024-0057/battle-results.json` / `artifacts/battle-cycle-20261024-0057/VALIDATION.md` 区分每次代码身份、程序完成与策略健康。前期误停/帧错误、输出目录准备失败均保留；不能把所有历史场次或 runner exit 0 统称为通过。自然对局 420 秒判平仍是判平，不宣称具备稳定胜率；不同策略也不冒充旧 worker_rush 基准的严格可比回归。
- 原生命令归因仍为有界启发式：只有原攻击目的地仍在的队列前缀才解释为局部自动攻击/绕路，玩家排在其后的命令仍单独检查；ATTACK 终点允许最多 5 单位的建筑占位吸附，MOVE 保留 2.5 精度。近身同形输入仍不可精确归因。已见敌方身份只用于解释已有原生订单，不加入 GameState 或策略可见敌情；每局身份记忆按最近观察保留最多 2048 个 ref，位置只保留 1 游戏秒，并移除当前明确己方/中立身份。敌方身份与目标距离分开判断。明确 MOVE/STOP、改目的地与未知 ref 等反例继续受测。
- 当时版本是单基地纯枪兵的控制闭环，尚未加入多兵种转换、扩张、治疗、局部战力估值与完整命令生命周期账本；真实补给提交后的未观察窗口、同区域 BUILD 归因、既有投影子集边界仍保留。是否需要更复杂决策，应在这个可观察闭环上继续测强度。

## 前轮固定场景真机验证（2026-10-23 起，当时版本）

- 当时收口判定：**T32 DONE（本轮当前版本固定场景验收）**。本轮实测源码为 `66a1017`（生产修复 `b068366` 加事件刺激调整）；证据根为 `artifacts/repair-live-20261023-225515/`，汇总 `artifacts/repair-live-20261023-225515/acceptance-results.json`。本条只描述该次版本，不改写下面旧卡在当时的失败/未覆盖状态，也不等于所有模型边界已修复。
- 炼油厂重复派工已修复：自动批次在预算前识别己方生产者的同能力、同气矿 `target_tag/target` 建造订单；包括队列中非首项与玩家接管工人的已观察事实。显式 `propose_macro` 候选合同、输入和数量保持；订单消失后下一 tick 可重新规划。不声称覆盖尚未进入快照的命令窗口。
- 固定控制 A/B 均按原 H/F1 判定 **PASS**，两场各 40 游戏秒、各 225 帧，执行错误和提交时使用 `user_leased` 的后台动作均为 0；A 只提交一次炼油厂，B 最大训练记账为 3。完整原 trace/几何/清理与源码等价证明在 `control-proof/`、`artifacts/repair-live-20261023-225515/control-source-equivalence.json`。它们实际运行于 `b0402a7` 加未提交修复，字节核验与随后提交的 `b068366` 相同；不把当时的 HEAD 伪写为后来的提交。记录器只在诊断进程中应用了基本值复制快速分支，旧 H/F1 原文件和所有判定未改。
- 原默认 6 只跳虫的第一轮仍是 **5/6**（P0-0 五项加显式建造）：事件工具 exit1，原始己方 HP 下降、driver 受伤回调、tracker took_damage 均为 0，未形成受伤见证。该失败原件在根目录 `terran-events/`，未改判/覆盖。随后既有 CLI 参数 `--enemy-count 12` 的诊断取得 **23 次 HP 下降/23 次回调**；默认刺激据此由 6 调到 12（`66a1017`），原受伤/归因/策略断言完整保留，`--enemy-count 6` 仍可复现旧条件。
- 当前默认 12 的完整 P0-0 五项及显式建造重新执行 **6/6**：三族基础语义、worker-rush、事件、建造均按各原工具判断。默认 12 的事件另有 **1 次 HP 下降/1 次回调/1 帧 tracker 见证**，pipeline_errors 空。两次 12 的有效见证不代表历史 6 条件已稳定，也未证明其每次差异的唯一原因；不是修改 driver/tracker 或删除断言取绿。
- E2 实际完成 **20/20 局**，按旧逐局真实分布复跑 Terran / worker_rush、AcropolisLE、Easy Zerg、420 游戏秒上限、macro 开启，每局独立外部客户端。原合并结果 `artifacts/e2-baseline-20261023-225515.json`：winrate=0%、crashes=0、apply_errors=0；结果分布 Tie=11 / Defeat=9，Tie/未知未改写成 Defeat。与旧 `e2-baseline-20261019.json` 的当前严格可比性/回归比较 **通过**（旧错误总数 5，新 0；旧基线原件未动）。局数按 games 真实分层核对，不依赖历史 meta.matrix 的单局描述。
- 本轮客户端身份分别留存：EXE PE `5.0.15.98370`、安装 Active `5.0.17.98370`、实际 Ping 协议 `5.0.15.98370` / base_build=data_build=98370。地图 AcropolisLE 内容和旧基线条件核验；只管理本次自有 PID，清理/父环境恢复逐场记录。短程结果见 `c1-baseline-20261023-225515-current-validation.log`；离线门禁数以重新生成的 STATUS 为准。
- 仍保留的范围：投影子集、启发式事件/同区域 BUILD 归因、未观察命令窗口、完整显式命令跨入口仲裁与完整生命周期账本。本轮通过只覆盖明确的固定控制/P0/E2条件，不外推任意地图、难度、时限或统计上的完整对战能力。

## 历史记录（以下状态按当时结果保留）

以下“尚未复验 / NEEDS_REVIEW / NOT_COVERED”是各旧卡当时的状态；当前版本的新增验证与边界以上节为准。旧失败及原始证据未被新成功冲销。

- 真机 T32（2026-10-22，Base98370/AcropolisLE/Terran vs Easy Zerg）的逐帧重复补给已定位到显式训练重试路径：`train_unit_now -> build_supply_now` 在卡人口时被每帧 drain 反复调用；关闭自动运营的离线 pipeline 仍可复现（同快照纯 `plan_macro` 无补给候选），因此不能归因于 T20 自动过滤失效。T32A 已离线修复：训练隐式补给只提交经 `filter_observed_pending_supply` 过滤的供给 Intent，显式额外补给合同不变；尚未真机复验。
- 真机 T32 接管口径更正：原探针只记录回调编号，90→128 约为 38×4/22.4≈6.79 游戏秒，不能称“5 秒内改派”；独立离线探针曾复现“同帧登记接管后自动规划仍使用该工人”的缺陷。T32C 已离线修复常规自动宏与训练隐式补给两条后台路径：候选生成读取本次 `pool.user_leased`，被接管工人仍计入真实数量/事实，只从执行者选择中排除并可在有替代工人时继续计划；尚未真机复验。完整显式命令/跨入口优先级仲裁、以及下一次真机实际 game_time/当帧 user_leased/提交来源的记录仍未完成。
- T32F 第一版控制记录组件的离线校准不足以判完成（2026-10-22 复核）：无自动宏/无 pending 仍可假 PASS、真实 GameState 序列化成 str、implicit helper shadow 签名错误、历史 output 被后续修改污染、合法 shadow 被拒。T32F1 用真实 LivePipeline/RecordingPort 与真实规划接缝的合成流程补齐组件，42 项离线自检通过（合成非真机）；旧 A/B 仍 NOT_COVERED（原 player episode 压力 0、B 延续压力缺失），BUILD 误判/retain、未观察命令窗口、数量上界 3 与五座真实供给等事实保留。F1 组件未经过真实 SC2 runner，不能写成新真机记录器已验证；T32E/T32 仍 NEEDS_REVIEW。
- T32I 固定条件真机控制复验未执行（2026-10-22；事后离线复核确认当时按前置失败停止是正确的，不是真机结果）：原离线前置的完整入口自检实测 2 failed / 1 passed，失败 manifest 为 `Phase=launch`、`Error=Access to the path '...AppData/Local/Temp/t32-control-<随机id>' is denied`、`Started=false`、`OwnedPid=null`；none/nonzero 尚未进入 fake backend，因此**不能**归因为返回码映射（0/3/7）缺陷，原测试把完整 data 当 assert 消息被 pytest 截断、未单列 Phase/Error，属诊断不足。T32I1 仅替换子进程 TEMP/TMP 为受控子环境、保留同一原 runner 与 0/3/7 断言：新自检 3 passed，父进程 TEMP/TMP 前后不变，未启动 SC2、未创建 PID/网络、未生成 c1 记录；这不是 I 的真机通过。地图口径同步更正：`%USERPROFILE%/Documents/StarCraft II/Maps` 不存在不等于地图缺失，`sc2.paths.Paths.MAPS` 指向安装目录 `C:/Program Files (x86)/StarCraft II/maps`，`sc2.maps.get('AcropolisLE').data` 只读可读 **2,829,058 字节**、SHA256 `8f9e0d769a9e2d639b335f45f4702cd654e22ac34927e86ed184aa89c4f7dc71`；本轮不重建 Documents 目录、不复制/下载/重装地图，也**不**因此宣称客户端已能成功开局或寻路。I/T32E/T32 仍 **NEEDS_REVIEW**；T32H 的 DONE 仅指离线准备；旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份均保留。
- T32H 控制复验工具离线接线（2026-10-22）：复用 F1 只读记录器，H 新控制器/专用 PID runner 已完成离线接线与预演——H 自检 46 passed、F1 42 passed、ruff/format 通过；默认 plan 与 --preflight 均 exit0、starts_client=false 且不创建输出目录；runner 默认计划模式不启客户端；合成 A/B PASS（provenance=synthetic，事件 32/37）仅证明真实 Python 接口链路，不是 native 调度/命令生效或真机证据。G/G1/A/B/C 仍待真机复验；旧 A/B NOT_COVERED、事件间歇性、T32D 单场有效见证、五座供给未观察窗口、同区域 BUILD 启发式边界与旧 E2 日期均保留。T32E/T32 仍 NEEDS_REVIEW。
- T32I2 受控子环境真机 A 单次执行（2026-10-23，scoped_launch 新入口，A 仅一次）：A 实际调用一次，外层 `runner_exit_code=3`（**外层 runner 的失败码，不是 SC2 启动/退出码本身**）、原 runner 结果为 `Phase=listen`、`Error=Owned PID did not obtain its listener`、`Started=true`、`OwnedPid=41892`、`CleanupError=null`；自有 SC2 进程启动后未在监听窗口内获得 50321 监听，无 raw 帧、无 `control-a/` 控制目录、未进入对局；现有记录**无法区分**进程提前退出、其他 PID 占用监听、等待超时三种原因，需后续诊断（按规则未重试）。随后清理仅收尾自有 PID，SC2 进程不残留。B 未执行。父进程 TEMP/TMP 未变，子进程 TEMP/TMP 隔离在 `artifacts/t32i2/client-temp-a/`（保留缓存，未纳入逐文件证据哈希）。客户端版本口径：安装目录 `.build.info` 的 Version 为 **5.0.17.98370**，而 `SC2_x64.exe` 的文件版本为 **5.0.15.98370**；两者来源不同，**不能**据此认定客户端降版，也无需更新客户端。地图 AcropolisLE 仍为 2,829,058 字节、SHA256 `8f9e0d76...`。A 未通过，不能作为复验通过证据；本次未生成 c1/e2 证据；I2、I、T32E、T32 均 **NEEDS_REVIEW**，I1 的 DONE 仅指离线隔离与口径更正。
- T32I3 离线启动诊断（2026-10-23，仅离线、未启动 SC2）：新增 `artifacts/t32i3/diagnostics` 下的 owned_runner.psm1、run_control.ps1、probe_identity.ps1 与假对象测试；监听结果区分为 owned_listener / owned_exited / foreign_listener / deadline / process_inspection_error / listener_query_error，保留有界采样、单调耗时与清理前 PID/HasExited/原生 ExitCode（未知为 null）；完整 PS 入口用 fake process/listener/clock/sleep + synthetic backend 覆盖 0/3/7、预检/启动/监听/后端/清理/双异常/环境恢复/外来 PID 不误杀等分支，新自检 **38 passed**；旧 I2+I1/H/F1 接口 in-place **102 passed + 1 旧 I2 默认计划测试**因真实 A 留下 `client-temp-a` 证据而失败，该测试在隔离副本中 **1 passed**（合计 103，非回归）；ruff/format/AST 通过；未启动 SC2、未连接 50321/50322、无 PID/raw/c1/e2，父 TEMP/TMP 未改。版本身份 probe 只读记录 EXE PE 版本（FileVersion `5.0.15.98370` / ProductVersion `Version 5.0.15.98370`）与 `.build.info` Active Version（`5.0.17.98370`）为不同来源，不能据此推断降版；本卡未连接客户端，`protocol_game_version`/`protocol_base_build` 均为 null。I2 commands 中 `artifacts/t32i2/logs/09-execute-a-stdout.log` 未实际存在；实际已校验的外层原件是 `outer-a.log`，仅在本报告更正引用，未向旧目录补文件/未重写旧清单。I3 DONE 仅代表离线诊断准备完成；I2/I/T32E/T32 仍 **NEEDS_REVIEW**，旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 近似、旧 E2 身份保留。
- T32I3A 离线诊断合同修正（2026-10-23，仅离线、未启动 SC2）：复核 I3 发现四个可复现缺口——**空监听被误当查询错误**、**cleanup 未发出停止却记 stop_issued=true**、**采样上限误报 deadline**、**launch 抛异常却记 actual_launch_attempted=false**。I3A 在全新 `artifacts/t32i3a/diagnostics` 副本修正：只把 Windows `CmdletizationQuery_NotFound`+ObjectNotFound 精确转成空结果（权限/CIM/其他 ObjectNotFound/同 ID 不同类别仍报 listener_query_error）；cleanup 明确回报 `StopIssued/Stopped/ExitCodeAfter`（无可靠回执时 `stop_issued=null` 并说明未知，已退出不 kill、仍存活恰一次 stop、清理后码单独记录）；`MaxSamples` 只截断样本存储、不缩短 45s/200ms 等待；Launch 前独立置 `actual_launch_attempted=true`，`handle_obtained` 仍由句柄决定。验收：参考合同 **14 passed**、原 I3 断言在隔离回归中 **38 passed**、ruff/format/AST 通过；默认计划无副作用；未连接 50321/50322、无 PID/raw/c1/e2，父 TEMP/TMP 未改。**I3A DONE 仅关闭上述四个离线阻断，不证明 I2 listen 根因、也不证明新工具已通过真实 SC2**；I3 原工件保持当时身份与哈希。I2/I/T32E/T32 仍 **NEEDS_REVIEW**；旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份保留。
- T32I3A1 精确身份收尾（2026-10-23，仅离线、未启动 SC2）：I3A 的默认无匹配判断仍用前缀 `-like 'CmdletizationQuery_NotFound*'`，会把相似但不同的错误 ID 误吞为空结果；I3A1 在全新 `artifacts/t32i3a1/diagnostics` 新副本中仅将该子表达式替换为精确 `-eq 'CmdletizationQuery_NotFound,Get-NetTCPConnection'`，ObjectNotFound 类别判断原样保留，其余字节/45 秒/200ms/清理/Launch/采样逻辑不变（同目录的 run_control.ps1 逐字节复制）。验收：新增近似 ID 负例在原 I3A 实现上 **1 failed / 14 passed**，修正后 **15 passed**；原 I3 隔离回归 **38 passed**（0 failure/error/skip）；ruff/format/AST 通过；`prepare_exact_copy --action check` 证明新 module 仅一处替换、新 entry 逐字节相同；未连接 50321/50322、无 PID/raw/c1/e2，父 TEMP/TMP 未改。**I3A1 DONE 仅关闭该精确身份边界，不证明 I2 listen 根因、也不证明新副本可作真实入口**；I2/I/T32E/T32 仍 **NEEDS_REVIEW**，旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份保留；I3/I3A 原工件保持当时身份与哈希。
- T32I4 单次启动—监听诊断（2026-10-23，唯一一次真实启动；未开局、未连 SC2 API/WebSocket、未跑 A/B/控制器/P0-0/E2）：固定 Base98370，Start-Process Hidden + scoped 子 TEMP/TMP，并新增 stdout/stderr 重定向（与 I2 条件不完全等同）。自有 PID 19920 身份/路径匹配后启动；45 秒截止、配置 200ms 休眠（本机实际采样间隔约 1 秒，共 13 次采样）：12.198 秒为最后观测存活，13.434 秒为首次观测退出，期间 50321 无监听，清理前原生 ExitCode=**536936448 (0x20010000)**，Outcome=`owned_exited`，未取得监听。清理时已退出：`stop_issued=false`、`stopped=true`、`exit_code_after_cleanup=536936448`、`CleanupError=null`；未按名称清理其他进程。父 TEMP/TMP 未变、`SC2_EXTERNAL_PORT` 原本不存在并已恢复，前后 SC2 进程数与 50321/50322 监听均为 0；stdout/stderr 均 0 字节；Application 1000/1001/1002 在观察窗口内无匹配事件（查询成功但无匹配）。该结果把失败定位到**自有 native 客户端启动后、监听前**：TEMP/TMP 设置成功，runner 查询与清理未见错误；客户端退出根因仍未知，不能据此证明或排除 I2 根因。**I4=NEEDS_REVIEW（未取得监听）**；I2/I/T32E/T32 继续 **NEEDS_REVIEW**，旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份保留；I3/I3A/I3A1 原工件保持身份。
- T32I5 PowerShell 先启动客户端的单次监听对照（2026-10-23，唯一一次真实启动；不开局、未连 SC2 API/WebSocket、未跑 A/B/控制器/P0-0/E2）：固定 Base98370；由 Medium PowerShell（真实 RID 8192、WinSta0/Default、session 1、非 AppContainer，launcher PID 5768/in_job=true）直接启动，客户端启动前无 Python 包装器；子 TEMP/TMP 经 Start-Process -Environment 传入全新 client-temp（父环境未变）。自有 SC2 PID 25232 路径/身份匹配，实测子进程 RID 8192、非 AppContainer、session 1、in_job=false；监听轮询在 5.811 秒取得该自有 PID 的 50321 监听（Outcome=owned_listener；配置 200ms 休眠，实际采样间隔约 1.2 秒），status=MEDIUM_LISTENER_OBSERVED、外层 exit 0、game_started=false、game_backend_started=false、native_start_invoked=true。取得监听后本地无操作回调即清理：stop_issued=true、stopped=true、exit_code_after_cleanup=-1、CleanupError=null；前后 SC2 进程数与 50321/50322 监听均为 0，父 TEMP/TMP 与 SC2_EXTERNAL_PORT 恢复，stdout/stderr 均 0 字节。该结果支持“启动上下文差异是重要因素”（PS-first Medium 下本次成功），但不回溯填充 I4 当时令牌，不宣称历史失败唯一根因；本次调用顺序/子环境传递/输出目录与 I4 并非严格单变量对照。**I5 DONE（仅 Medium PS-first 启动/监听对照）**；I4/I2/I/T32E/T32 继续 **NEEDS_REVIEW**，旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份保留。
- T32I6 沿 Medium PS-first 路径的固定 A/B 控制复验（2026-10-23，仅 A 实际启动一次，B 未执行；未跑 P0-0/事件/显式建造/E2）：Medium PowerShell（RID 8192、WinSta0/Default、session 1、非 AppContainer）直接启动；自有 A 客户端 PID 7828，实测子进程 RID 8192、非 AppContainer、session 1、in_job=false，5.188 秒取得 50321 监听。API Ping 成功：status=launched、base_build=98370、data_build=98370、protocol_game_version=5.0.15.98370、无协议错误；随后实际创建并运行 40 游戏秒对局（结果 Tie），但原 H/F1 原始 summary 为 **NOT_COVERED**：failures 空，not_covered 含 “no observed pending provider / no direct MOVE and observed player episode / no original-episode actual call + shadow + alternative submission / fewer than three actual automatic planner calls / no actual automatic provider submission / no original MOVE before 5s / controller did not obtain its original preset/MOVE witness”，`qualified_calls=[]`。因此 A 未达到合同门槛，B 未启动（attempts=1）。清理：native exit 0（客户端先自行退出）、stop_issued=false、stopped=true、CleanupError=null；外层 exit 1、backend exit 1；父 TEMP/TMP 与 `SC2_EXTERNAL_PORT` 恢复，前后 SC2 进程与 50321/50322 监听均为 0；A 的 stdout/stderr 均 0 字节。**I6=NEEDS_REVIEW（A NOT_COVERED，B 未执行）**：本次证明 Medium PS-first 下启动、监听、API Ping 与实际开局可成立，但控制覆盖未通过，不能据此升级 I4/I2/I/T32E/T32；旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份保留。
- T32I6A 离线几何采样修正与落点观测准备（2026-10-23，全程离线、未启动 SC2/API）：修正 `driver/real_game_port.py` 的 `_capture_map_geometry` 两处取样索引——`pathing[min(y * step, height - 1), min(x * step, width - 1)]` → `pathing[y, x]`，`height_data[...]` 同理；`range(0, size, step)` 已是世界采样索引，不能再乘 step。新增参考测试 `tests/driver/test_repair_geometry_sampling.py`（15 例，覆盖 step1/2/3、非方/奇数尺寸、非均匀输入、尾部不重复 clamp、可走原点采样等），修复前真实红灯 **10 failed / 5 passed**，修复后 **15 passed**。新增 `artifacts/t32i6a/diagnostics/geometry_observer.py`（旁路冻结原 H `path_target` 输入/输出/异常，不改变原调用与评估）及离线自检：观察器 21 例 + 原 H/F1 兼容 88 例 = **109 passed**；`synthetic-examples` 覆盖 A/B/非均匀 capture，全部 provenance=synthetic。I6 当时未记录实际 `port.map_geometry`，**不能据此证明该采样缺陷是 I6 唯一根因，也不追补旧轨迹或宣称真机已修复**；本卡只离线修复独立缺陷并准备未来真机观察。门禁：ruff/format、mypy 324 files/0 error、`pytest tests/driver tests/architecture` 133 passed、`check_assets --phase fixed` 通过。I6/I/T32E/T32 继续 **NEEDS_REVIEW**，旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份保留。
- T32I6B 带几何观测的固定 A/B 尝试（2026-10-23，A 实际启动一次、B 未执行；未跑 P0-0/事件/显式建造/E2）：离线包 43/43 校验通过；离线自检 **191 passed**（运行时把包目录临时移出 `artifacts/t32i6b` 以满足测试“默认预检不得创建该目录”的既有断言，跑完原样移回；未改断言）；ruff 通过。默认计划 `plan_only=true`；预检 exit 0、A/B `ok=true`、`starts_client=false`、launcher RID 8192，但捕获到的预检输出未包含卡面要求的 `geometry_prepared=true / observer_active=false` 字段，因此该子项未能作为已证事实。A 由 Medium PS-first 启动自有客户端 PID 38804（子令牌 RID 8192、非 AppContainer、session 1、in_job=false），7.506 秒取得 50321 监听；backend 实际创建并进入 40 游戏秒对局（stdout 可见 launched/init_game/in_game，stderr 有 1 条 t4.82 的 SC2 拒绝动作），但 **backend 超过 120 秒墙钟上限**（failure_phase=python、elapsed=132.4 秒），未产出 a-backend.json、`control-a/` 或 `a-geometry/`，无 H/F1 结论、无几何侧车、无 raw/summary；外层 exit 1。清理：强制停止自有 PID（stop_issued=true、stopped=true、exit_code_after_cleanup=-1、CleanupError=null）；父 TEMP/TMP 与 `SC2_EXTERNAL_PORT` 恢复，前后 SC2 进程与 50321/50322 监听均为 0；stdout/stderr 保留。B 未执行。**I6B=NEEDS_REVIEW（A backend 超时，无 H/F1/几何证据，B 未执行）**；本次证明 Medium PS-first 下启动、监听、API 握手与实际开局仍可成立，但无法判断 A 业务覆盖或几何观察效果，不能升级 I6/I/T32E/T32，也不宣称 I6 根因或几何缺陷已修复真机行为；旧 A/B NOT_COVERED、T32D 单场见证、事件间歇性、五座供给未观察窗口、同区域 BUILD 边界、旧 E2 身份保留。
- T32G 功能补充校准（T32G1）：G 的 build 指纹/retain 主修复保留，但 G 遗漏了两类行为——合法无目标 HOLD/STOP/技能指纹被丢弃（系统自己的命令触发接管），以及 build 未校验 catalog 类型（marine/SCV 等非结构可登记）。G1 已离线修复：非建造能力保留可空目标指纹，建造必须 entry.kind==structure 且非 addon/有 ability/合法目标；HOLD/STOP/技能无目标兼容仅恢复原能力+ref 语义，未加白名单。G1 参考 23 项通过（当前修复前 19 failed/4 passed），旧 G 40 项与定向回归仍通过，G 局部回放 A=641/B=702 指纹不匹配 0、B 混合队列 7 帧仍检出。仅离线，未真机复验；T32E/T32 仍 NEEDS_REVIEW。
- T32G 离线修复（2026-10-22）：自身 BUILD 被误判为玩家接管的两个原因已修——register_intent 可用 catalog 生成结构/ability/target 指纹（非 addon、非空 production_ability、气矿 tag/text 归一），普通点建造按每轴 ≤10（zerg ≤12）有界落点搜索匹配，MOVE 仍用 2.5 容差；pipeline 在 pool.sync 后用 known_refs 清理预期并保留 free/user_leased 当前己方单位。40 项参考测试通过，旧 E 局部回放 A=641/B=702 单 BUILD 检查指纹不匹配 0、两场首次原玩家 MOVE 仍检出（B 混合队列 7 帧仍为真）；但同 ref/同能力/同区域玩家建造仍不可区分，未观察窗口/完整账本未做，且未真机复验。T32E/T32 仍 NEEDS_REVIEW。
- 真机 T32E 收口尝试（2026-10-22，Base98370/AcropolisLE/Terran vs Easy Zerg，debug 10 marines + all_resources，40 游戏秒，strategy_ref=None；共两次对局尝试，均已停在控制阶段）：控制 A 原玩家 MOVE 租约为 frame2–66 / t0.179–11.607，旧 10 次 pressure 全部发生在 t23.750 之后的另一段租约（该段由自己的 depot 建造被误判接管产生），原玩家 episode 内有效压力为 0；旧 corrected evaluator 的 ok=true 不能作为 A 通过。控制 B 按提交时间+帧队列余量重算上界为 3，末态 1 已产出 + 1 正在训练 + 1 排队；旧“5”是把未来提交计入早期帧的污染。B 在首次 pending 观察（t1.071）前有 5 次显式/重试补给提交（t0.179–0.893，随后真实形成 5 座不同 depot），属于未观察命令确认窗口的真实残余，不宣称跨帧去重完成；已观察 pending 后未继续补给这一点有效。两场全部后台提交均未使用提交时已在 user_leased 的 ref。
- 真机 T32E 另有独立业务缺陷（当时未修，G/G1 已离线处理但未真机复验）：UserTakeoverDetector._intent_ability 缺少 build 指纹，pipeline 又按 flow refs retain 预期；自己的 TERRANBUILD_SUPPLYDEPOT 会被误判为玩家接管（B seq4/t0.179 与 seq8/t0.357、A 第一座 depot/refinery 均有见证），需独立业务卡处理，不能加 build 白名单或改写真实 MOVE 来消除。A 的 1 条 refinery apply_error 仍单独保留。
- T32E 最早控制 A 启动失败应更正为：客户端 PID=36092 已监听后，Probe slots 缺 pipeline 字段的 AttributeError，未调用开局流程；不是 --out 参数绑定错误。控制 B 失败后按卡停止，原 P0-0 五项加显式建造一项与 E2 均未执行；T32E/T32 仍 NEEDS_REVIEW，T32D 分层受伤见证继续有效。
- 真机 T32 事件诊断（2026-10-22，T32D；同条件 30 秒/Terran/AcropolisLE/6 zerglings/2.0 秒到达；只读观察器包裹原 `tools/e2e_events_real.py`，仅一场、未跑第二场）：实测 168 帧，己方单位 HP 下降 6 帧、己方建筑 HP 下降 0 帧；6 次 `unit_took_damage` 回调的 payload ref/amount 与相邻帧 HP 差逐帧一致（同一 ref 45→15，每跳 -5，attacker 均为 `zerg/zergling`），tracker 6 帧均含 `took_damage` 且 damage_sources 一致，策略累计 146 帧观测到 `took_damage`；原工具本场 exit 0（PASS）。此前两次同条件失败（仅 engaged、无受伤见证）仍在案；因此事件失败呈间歇性，根因仍未定，不能判定 tracker 回归或已修复，也不能把本场采集成功当作 T32 事件通过。轨迹身份：`artifacts/t32d/events-01/` 与 `artifacts/c1-baseline-20261022-191612-t32d-events-01.log`，哈希见 gitignored 清单。

## 前向补兵固定6组配对验证（2026-10-27）

- 冻结旧fe79288/新0a78f2e，6个新种子6011–6016交错、每版6局；真实独立Git archive、同一CPython3.12.14及67个锁定依赖，实际源码/参数/种子/出生位置核验，开局180秒原始轨迹与动作6/6组完全一致。旧版Victory=4/Defeat=0/Tie=2/unknown=0；新版Victory=6/Defeat=0/Tie=0/unknown=0。双方获胜的4组配对游戏耗时差中位数-46.61秒（新版−旧版），所有胜负/平局/未知保留，6种子不证明稳定总体胜率。
- 健康无局部敌情而仅为接补兵整队返家：旧8次/已完成回程398.04秒，新0次/0.00秒；真撤退/回防不当浪费。新版发出/到达/入组后原生攻击81/56/56，机制覆盖{'PASS_RENDEZVOUS_FUNCTIONAL_ONLY': 4, 'NOT_COVERED': 2}，获胜不冲销未覆盖，全部晚生/召回/未入组ref留在分母；原生ATTACK不是单兵伤害证明。
- 正式12局原生拒绝旧/新=2/1、本地未执行=561/252、意外停止=0/0；所有接管推断、错误与不变量见逐局表，未宣称全部精准归因。正式批次前另2次诊断访问冲突均保留（全任务14次启动，2次胜负未知）；不启SC2的独立程序复现可选faulthandler定时堆栈触发崩溃后，仅关闭此诊断、保留外部超时与原始记录，双方策略/种子不变。未改产品代码/环境依赖，不追加到显著、不自动扩大Medium/换图压力批次。
- 完整原始记录、配对表、逐ref机制、失败归因与分析局限：`artifacts/rendezvous-paired-safe312-20261027-215519/REPORT.md`、`artifacts/rendezvous-paired-safe312-20261027-215519/comparison.json`、`artifacts/rendezvous-paired-safe312-20261027-215519/mechanism-analysis.json`。旧20局/T32/T32E与E2不改判。

## 拒绝定位、6015复盘与Medium8局（2026-10-28，批次起点20261027）

- 用户指定2→1→3，先确认SDK321/208为兵营工人CouldntReachTarget（旧6015两版同刻同ref），普通兵营未检验指定工人路径；旧最终落点/具体阻挡未知，未冒充修复。再分解6015慢82.14秒：撤退/返家/第二波相同，主要是局部敌情无近伤害采样+42.86秒、低移动+33.21秒，目标仍enemy_at_objective；附近低价值/未知接触钉住目标是候选，非已证全部原因，不把未知判清场。
- 保持旧fe79288/新0a78f2e，固定4组种子7011–7014、同锁定3.12环境、AcropolisLE/MediumZerg/900秒；实际8次启动，无重试/扩样，开局180秒一致4/4。旧Victory=2/Defeat=0/Tie=2/unknown=0，新Victory=3/Defeat=0/Tie=1/unknown=0；双方都赢2组，中位差-42.14秒（新−旧），个体差=[-163.3928571428571, 79.10714285714289]；其余局不伪造胜利时间。四组不证明稳定胜率、不与旧Easy样本混算。
- 真撤退后经济/训练/下一波新兵原生ATTACK和再接敌逐局保留，循环状态{'RETREAT_REINFORCE_REATTACK_CONTACT_OBSERVED': 15, 'RETREAT_LOOP_NOT_FULLY_OBSERVED': 1}；未触发不记PASS。新发出/会合/主组原生ATTACK=[35, 34, 34]，覆盖{'PASS_RENDEZVOUS_FUNCTIONAL_ONLY': 3, 'NOT_COVERED': 1}；健康补兵返家旧/新=5/0次；原生拒绝=0/0，意外停止=0/0，未会合、接管推断与本地未执行均保留。旁路仅记录实际建造/落点和当前目标接触，不改命令、无额外RPC；全程产品代码不变，旧T32/E2不改判。
- 7013新版有约130.71秒的低移动/无近伤害窗口，目标12格接触仅王虫，局部/目标敌力0却持续enemy_at_objective，支持后续窄查非武装飞行接触的目标守护；不等于这段时间都能节省。7014两版均平局，新版无会合触发；本批未重现兵营拒绝，不能说已修。
- 结果、原始调用与观察局限：`artifacts/rendezvous-followup-20261027-233256/REPORT.md`、`artifacts/rendezvous-followup-20261027-233256/diagnosis/native-rejections.json`、`artifacts/rendezvous-followup-20261027-233256/replay/6015-analysis.json`、`artifacts/rendezvous-followup-20261027-233256/comparison.json`、`artifacts/rendezvous-followup-20261027-233256/loop-analysis.json`。

## 非战斗飞行接触有界观察（2026-10-28）

- 产品`c563e886f116e142d03caa0a42b77445269602b8`仅让目录已知、当前确认飞行且对地/对空武器均0、非worker/caster且无attack能力的单位进入既有20游戏秒观察；不删除世界实体/记忆，不宣称区域为空，UI说明保留敌情后转查。未知/旧资料/地面接触、工人、建筑与武装/施法单位仍守目标，混合危险/受伤/回防重启或中断观察；未改全局阈值、兵权或宏/命令生命周期。
- 新增27例、定向182例及产品提交前完整1700 passed/1 skipped、mypy359 files/0 errors、覆盖率89.16%通过；没有放宽预算。单场自然Medium7013在585.54开始观察、605.54换目标，20.00秒后实际提交并有606.25秒原生ATTACK匹配新落点，当前王虫有真实flying/双DPS0资料，empty标记false。
- 本任务只启动1场，无重试：Victory 694.82秒（旧同种子840.36秒），原生拒绝0/意外停0、本地未执行124保留。前605.54秒已采样己方世界/实际提交一致；一场复用种子仅证功能，不证明总体胜率/提速。原生记录不是换目标后旧目标敌人的完整清单，敌情保留/不造击杀另由真实pipeline测试直接断言。旧原始结果和T32/E2不改判。
- 报告、逐时刻与原生命令证据：`artifacts/objective-noncombat-20261028-004241/REPORT.md`、`artifacts/objective-noncombat-20261028-004241/native-analysis.json`。

## 7014复盘与非战斗飞行修复的固定Medium回归（2026-10-28）

- 按1→2→3，先离线查共同平局7014：两版记录/动作全同，前线35已到旧点，3只工蜂在射程外；600秒后280/280采样局部敌力非0挡住刷新，终局前145.36秒无附近敌掉血。经济/训练/两轮再攻继续，定位为已见工人追击/实际攻击点更新缺口；旧日志不含完整视野/路径，未修、不忽略工人或伪造清场。
- 再冻结修复前bb35f41/后c563e88，两版均有前向补兵，唯一政策差为无武器飞行守护；新8011–8014交错4对8场Medium、同锁定3.12/67包，无重试扩样。前/后各4胜0负0平0未知，四对耗时差均0，全部实际提交相同；完整诊断投影仅2/4相同，另两组有approaching状态差异。新增20秒非战斗观察/转查0，本批机制NOT_COVERED，不能新称提速/稳定胜率。旧7013功能见证保持独立。
- 8局14次真撤退（每版7、配对重复）均见收入/产兵/新兵主组原生攻击/再接敌；每版298初见步兵中262有主组原生攻击，不冒充全部参战或单兵伤害。每版补兵发出/到达/主组攻击=[55, 17, 17]，覆盖{'PASS_RENDEZVOUS_FUNCTIONAL_ONLY': 2, 'NOT_COVERED': 2}；健康仅为接兵返家0/0。原生拒绝0/0、意外停0/0，本地未执行376/376和推断接管保留。8011有相同16.07秒工人相关低移动段，混有旧broodling贡献；未知/记忆/工人收尾边界不靠全胜冲销。
- 阶段结论：当前基本作战闭环有小范围实际证据，飞行窄修复保留且本批未见动作退化；完整自主收尾仍OPEN，下一候选是安全追向当前已见经济目标，不是增加复杂算法。报告/复盘/全表：`artifacts/objective-stage-validation-20261028-012953/REPORT.md`、`artifacts/objective-stage-validation-20261028-012953/diagnosis/7014-analysis.json`、`artifacts/objective-stage-validation-20261028-012953/comparison.json`、`artifacts/objective-stage-validation-20261028-012953/stage-assessment.json`。未改产品源码/依赖/预算，旧T32/E2不改判。

## 当前已见经济目标的有界追击（2026-10-28）

- 产品`ce244512ac9427bde4b432689ebcf5cb725b0cba`仅给已抵旧点的主力更新当前可见经济目标坐标：当前catalog/地面/武器事实、至少4人及多数到达/能对地、HP≥50%、近5秒无受伤、前线与目标19格内无其他战斗或未知/旧接触，沿用己方≥敌方×1.3评分；已有目标在射程内不换，建筑考虑footprint。锚点19格、更新至少5秒且位移>2.5、保留同ref；新波次重置。回防、劣势、单兵接管和取消优先，不删敌情/伪造击杀清场，不改宏、兵权或会合。安全是局部启发式，不保证隐藏敌情/路径。
- 新增46项、定向286项，提交前1746 passed/1 skipped、mypy362 files/0 errors、覆盖89.28%与ruff/format/预算通过。初期Flow测试换帧假设、测试注解/lint和一条检查路径已在首次产品提交前修正并留日志；未改Flow来迁就测试。
- 真机最终预先冻结同7014双版本各1场、实际2次启动，无重试追加；两版都含前向补兵与飞行修复，同锁定3.12/67包/Medium自然条件。前Tie899.82，后Victory634.82；570秒前己方采样/实际提交同，570秒从旧点更新到(140.5198,22.6238)工蜂，570.18原生ATTACK距请求点约0.13格，前线均距11.21→1.60，该ref在571.07–571.61有3次HP下降。后续618.39转向已见气矿；不造击杀，也不把约1秒采样当每调用raw快照。单个复用问题种子只证功能，不当总体胜率/速度结论。
- 原生拒绝0/0、意外停0/0，本地未执行55/35保留（时长不同，不作错误率收益）；4条真撤退补兵再战见证保留。前向会合本次仍NOT_COVERED，后发出15/到达0，胜利不冲销未会合。7014这个旧点卡住形态已功能关闭；其他武装/未知目标、路径、隐藏敌情和完整收尾的边界仍保留，不自动追加新批次。
- 报告、原始轨迹、实际提交/原生命令/HP与局限：`artifacts/visible-economy-pursuit-20261028-085306/REPORT.md`、`artifacts/visible-economy-pursuit-20261028-085306/native-analysis.json`、`artifacts/visible-economy-pursuit-20261028-085306/mechanism-analysis.json`；旧结果/旧T32各版本/旧E2不重判。

## 追击修复固定4对8局回归与阶段冻结（2026-10-28）

- 固定新9011–9014、前056838d/后ce24451，真实Git archive/锁定3.12环境/同Medium条件，交错8局仅各1次，无产品修改、重试或扩样。两版均2胜0负2平0未知，四对全程实际提交与己方采样投影相同，双胜2组耗时差均0。新增追击0次、回防压力0样本，相关保护NOT_COVERED；本批不新增提速/胜率/安全覆盖，旧7014功能证据独立保留。
- 16次真撤退后均见收入/产兵/新兵主组原生攻击/接敌；每版308初见步兵/258主组原生攻击。补兵发出/到达/主组原生攻击=[102, 69, 69]，覆盖{'PASS_RENDEZVOUS_FUNCTIONAL_ONLY': 3, 'NOT_COVERED': 1}，未会合保留；健康仅为补兵返家0/0，意外停止0/0。冻结ce24451为有限场景闭环版本，不声称完整自主收尾完成。
- 9011末态未知changelingmarine地面接触、记录武器资料非0，仍挡刷新，最后156.79秒无附近敌掉血；需核对真实身份/可攻击性，不直接忽略未知。9012末态仍未收完、存在有限地标重复转查；没有剩余敌方全图证据，不指认隐藏目标。9012两版同刻同ref的兵营321/208与科技室421/44各1条，未修；本地未执行277/277与推断接管保留。这些共同残余没有被本轮胜利/无差异冲销。
- 旧派生REPORT有一处封存后文字漂移（去掉“两边均”，结果不变），文件时间早于本轮；本轮只读，未覆盖/重写旧清单。旧正式c1匹配原封存、其余1124项通过，例外expected/actual与两份副本单独保存。报告/阶段结论/证据：`artifacts/pursuit-regression-20261028-104619/REPORT.md`、`artifacts/pursuit-regression-20261028-104619/stage-decision.json`、`artifacts/pursuit-regression-20261028-104619/integrity-exceptions.json`、`artifacts/pursuit-regression-20261028-104619/comparison.json`。旧T32/E2不重判，8局后结束。


## 未知接触确认与地图搜索轮次（2026-10-28）

- 产品a9b3b13/e4f31ac：未知地面接触保持原身份/武器与敌力，健康多数已到且可射击、近5秒无伤害、有评分余量时，10秒无目标伤害后尝试当前实体tag锁定；连续20秒无进展退避60秒，执行时必须仍为可见敌人。回防/撤退/接管优先。未新增伪装无害白名单，未把消失当击杀。
- 搜索改用真实静态pathing连通分量、资源区与有限网格；资源区优先，当前地图点短探查3秒，部分视野仍unknown。尝试轮次不再随8条/90秒短轨迹遗忘，最多96候选/100条记录；超时只算尝试，不算清空。采样连通不保证动态路径或全图视野。
- 实际6场：先固定4场均Tie并保留；收窄搜索后另登记2场，无重试。最终复用同9011/9012原始before配对，before2平，after1胜1平：9011 Victory648.93（原Tie899.82）；536.607秒前己方采样/提交相同，首次差是对当前未知ref的focus，之后实体未再当前可见并转资源点推进。9012仍Tie899.82，619.821秒前采样/提交相同；最终非基地资源点15/15有多数前线到达且进入尝试，继续走普通地图点；未完成900秒内全部网格，完整清图仍OPEN，剩余敌方位置未知。
- 最终三次focus均在下一采样不再观测到目标；约1秒采样未留下这些ref的原生tag攻击/逐次HP链，直接伤害覆盖NOT_COVERED，不补造击杀。9011提前胜利时资源到达2/15、尝试3/15亦保留。最终配对原生拒绝2/2（旧兵营321/208、科技室421/44）、本地未执行206/208、意外停止0/0、会合不变量违规0/0；未修施工残余，未用胜利冲销未到新兵或隐藏敌情。选定两问题种子不作总体胜率/速度证明。
- 新增40项，最终1786 passed/1 skipped、类型367 files/0 errors、覆盖89.44%，预算/依赖不变。报告与全部6次结果：`artifacts/contact-search-20261028-115017/REPORT.md`、`artifacts/contact-search-20261028-115017/all-six-results.json`、`artifacts/contact-search-20261028-115017/final-paired-view/comparison.json`、`artifacts/contact-search-20261028-115017/resource-arrivals.json`。旧T32各历史结论/旧E2与既有REPORT精确文字完整性例外均保留，不全局改判；本次不再追加真机。


## 旧坐标证伪与真实视野补查（2026-10-28，两个问题种子功能打通）

- 2f72236修正上一轮遗漏：实体不在场且旧坐标当前可见时仅标记坐标不再支持，保留原身份、正power与20秒不确定记忆；健康/战力余量/5秒无伤害保护下不再用它永久挡搜索，再见即恢复位置支持。当前敌人/未证伪迷雾敌情/回防/撤退/接管优先，不把未知改判无害。
- 搜索按真实visibility=0的可通行小片补查，而非仅到过资源点；近处空白优先，普通fog1不混作从未揭开，动态点需当前可见并真正靠近才完成。受阻40秒只暂缓60秒，不虚报清空或无限续期；静态采样不等于动态可达/全图视觉。
- 只复验9011/9012各1场、实际2次自有启动。前版e4f31ac封存基线1胜1平，本版两胜：9011 Victory671.96（旧648.93，慢23.04秒），9012 Victory679.11（旧Tie899.82）。9011对同unknown/changelingmarine tag实际Unit.attack后下一帧raw dead_units含该tag，取得原生死亡链，不只凭消失推断；9012两处真实0视野补查有实际ATTACK，随后重新观测并攻击hatchery完成对局。是两旧反例功能收口，不外推总体胜率/普遍提速。
- 两场未揭开的静态采样点3216→2204/2124，胜利时仍有未知地图，不能说全图100%覆盖；隐形、不可达目标与普遍自主侦察仍开放。旧/新原生拒绝2/2（原9012兵营/科技室残余），本地未执行208/147、意外停止0/0、会合不变量违规0/0，未覆盖/未到新兵保留。产品前全量1802 passed/1 skipped、mypy369 files、覆盖89.50%，预算/依赖不变。
- 证据：`artifacts/search-closure-20261028-135121/REPORT.md`、`artifacts/search-closure-20261028-135121/paired-view/comparison.json`、`artifacts/search-closure-20261028-135121/closure-analysis.json`。旧6场及其未收口口径保留当时身份，旧T32各版本/旧E2与精确文字完整性例外不重判；本轮无额外样本。


## 新种子固定回归与使用观察（2026-10-28，有限阶段冻结）

- 77149fd的产品代码等同2f72236，与990b90d/e4f31ac配对，四个历史未用种子10011–10014、同Medium自然条件、同锁定3.12与逐字节相同记录器，提前固定8场交错执行。实际8次启动、无重试/扩样/代码或阈值改动，全部来源/清理/环境恢复通过。
- 旧2胜2平，新4胜；两组都赢仅2对，新−旧为+24.46/0秒，中位+12.23秒，保留变慢，不称全面提速，也不把Tie算旧胜利时间。4对条件与开局180秒提交/采样一致，4个新配对样本不证明稳定总体胜率；与旧问题种子/Easy批次分开。
- 两版各6次真撤退后均有收入/产兵/新兵主组原生命令/再接敌见证；前向发出/到达/主组攻击旧79/61/61、新68/59/59，未会合不剔除。观察步兵266/263、主组原生攻击下界219/217；实际个体伤害不据此归因。健康仅为补兵返家0/0、意外停止0/0、on_step异常0/0、会合不变量违规0/0。
- 新真实视野补查6次均有0视野采样及实际ATTACK，覆盖3/4场、10012未触发NOT_COVERED；原生focus链旧5/5、新3/3。两版4场都无attack期模型基地压力见证，回防压力仍NOT_COVERED，未注入人工接管。原生拒绝1/1（10011同刻同ref兵营321/208），本地未执行173/129与推断接管记录保留，时长不同不作率收益；没有新增错误形态。
- 本批未见预登记的新退化，冻结2f72236为有限场景最小闭环，进入实际使用观察，不创建tag或自动追加更大/更难测试。施工残余、跨帧命令窗口、隐形/动态障碍/普遍鲁棒性仍保留。报告/全表/复核：`artifacts/search-regression-20261028-162541/REPORT.md`、`artifacts/search-regression-20261028-162541/comparison.json`、`artifacts/search-regression-20261028-162541/stage-review.json`。旧T32/E2、原精确文字完整性例外与既有两问题种子证据不重判。


## 正式驾驶舱试用（2026-10-28）

- 本机操作链路已分别验证：可见外部客户端/正式常驻入口、留空不限时、实际单兵接管及空闲5秒后归队、运行中关闭运营但继续策略、明确撤退解除策略、主动退出和自有PID清理。人工原始操作、两次完整胜局与自动短控制检查分开，不能合成“同一局全流程通过”或新的胜率基准。代码提交467ea1b/d10a152；使用单见`docs/LOCAL_PLAY.md`，证据见`artifacts/formal-use-20261028-193130/acceptance.json`。
- 当时的高频补给施工受阻：两局分别46/140条全部来自补给站本地预检查；后一局117次起点占地重叠、23次没有合格可达落点，并观察到有100矿以上但满人口最长约121.8游戏秒。历史记录和两局身份保留；后续修复与固定两局功能结果见下节，不把本地拒绝改称SC2原生拒绝。
- 一次自动短检过早关停供给，因满人口无法满足预登记的训练压力条件，保留为覆盖失败；更正为完工补给且有资源/人口余量后补检通过。没有追补旧实测或把功能短检查算进胜率。

## 补给建造者与网格空隙恢复（2026-10-28，两局功能复验通过）

- 产品代码`ebc83ec8f2c2194129a1a54a0054a864e9d3e84d`：driver将同帧已有原生工人/地面占地信息转成只读标记；供给候选先排除采矿起点受阻或正在施工的工人，再在可用工人中稳定选择。全部工人仍计入真实经济数量，玩家租约继续排除；driver不替换Intent执行ref、不移动其他单位，不放宽原起点/施工空间/工人tag寻路检查。
- 原81个粗网格全部不可达时，最多再查同一±8格邻域内208个遗漏整数中心，总计289个、最多两批放置/寻路查询；原三次失败上限和原生失败退避不提高。冻结候选摘要与接管/资源/人口合同回归通过。动态占地仍可能使此前合法的查询过时，不是完整跨帧命令账本。
- 提前冻结AcropolisLE / Terran sustain_push / Medium Zerg / 自动运营 / 非实时 / 上限720游戏秒，共两次真实启动、无debug/人工干预、无追加；源码全程不变。原生日志两局Victory，末态采样666.07/662.14秒。起点受阻/无可达落点本地拒绝均0，补给原生拒绝0/0，实际完工10/11座；21处实物落点均匹配原生提交检查坐标，其中第二局1座来自补查网格且实际完工。观察步兵62/78，不靠压掉所有建造/产兵来清零错误。
- 有至少100矿且满人口最长采样区间11.61/11.96游戏秒，无在途补给却满人口的对应采样区间均0；样本最大间隔约3.04游戏秒，不能据此声称逐帧零等待。旧121.8秒只作历史参考，非同种子对照，未证明整体提速或稳定胜率。两局on_step异常0/0，自有进程/端口均收尾，环境恢复通过；旧A的112份工件与清单哈希不变。
- 第二局保留1条兵营科技室BUILD_TECHLAB_BARRACKS 421/CantBuildLocationInvalid 44原生拒绝，不计作补给问题、不冲销。其他地图、长局拥堵、附件放置、未观察命令窗口仍开放；本次只关闭当前高频补给瓶颈，回到阶段B正常使用观察，不追加算法或胜率批次，不重判旧T32/E2。证据：`artifacts/supply-recovery-20261028-214535/REPORT.md`、`artifacts/supply-recovery-20261028-214535/analysis.json`、两局原始日志/采样和最终清单。

## 审计修复后的真机控制复验（2026-10-31）

- 原04e89ec首轮Medium实际产出10兵，但负对照人口不足，后续保护/撤退未覆盖；第二局仅API接受、无新帧。已封存一场实际游戏与失败第二次启动，不冒充通过。定位SDK每局Client.quit关闭了外部客户端，新增29a906f仅在外部连接模式保留native生命周期，仍由原PowerShell外层收尾，自有客户端正常退出不变。
- 改进控制准备后，冻结两局VeryEasy功能复验：单次10兵请求完整且有余量25.54秒未追加；18游戏秒观测窗内，施工/移动工人的保护有实际自动运营压力见证；10名撤退兵均观察到原生回家MOVE并进入7格内，已接管兵不被覆盖；同一API父服务/native PID两次create_game和in_game，参数相同、无中间stop。这里只证明当前人族控制子集，不是Medium稳定性/全种族/人工鼠标或总体胜率验收。
- 两局原生拒绝0，显式前置补给仍有2次本地起点受阻预检查后恢复；不把预检查称为付费建造或清除历史失败。SDK6项新回归和相关236项已通过；start.bat保持隔离，原4项入口静态失败仍属于未通过门禁，不宣称可发布全绿。
- 本轮未覆盖侦察完整归还、合体/幼虫、旧支援兵种、崩溃后重开。另有离线路由发现“补人口”匹配补组，“造补给站”等落到chat，未将这些词句发给游戏，另留别名待办。证据：`artifacts/live-audit-20261031-171041/REPORT.md`、`artifacts/live-audit-20261031-171041/verified-analysis.json`及独立两批原件。旧T32/E2不改判。

- 续验最终锁定3.12回归为1866 passed /4 failed /1 skipped，失败仍仅原start.bat缺失；15包覆盖86.29%（门槛86%），类型124源码和389文件Ruff/format通过。18秒只是观测窗，5/8秒空闲归还规则未变。自动STATUS保留旧生成身份，最新证据以本轮报告/XML为准，不称整体发布验收全绿。

## 本机统一入口交付（2026-10-31）

- 桌面新增普通“SC2 指挥舱”快捷方式，开始菜单同名文件夹集中提供启动、运行记录和说明。指定已有锁定CPython3.12环境，复用原`scripts/play_external.ps1`；启动终端可见，错误停留，不联网装包、不修改执行/防护策略。原start.bat不恢复，并从当前源码入口正式退役；历史安全检测不改判。
- 实际从桌面`.lnk`启动一次：自有SC2获得50321监听，驾驶舱8000返回页面/开局与退出按钮，服务状态为未开局/0帧；未进入对局。重复启动只报已有客户端、没有新SC2；通过正式退出接口收尾，backend exit0、cleanup_error=null、环境恢复，客户端/任务端口/入口进程均无遗留。四个快捷方式复读目标一致并保持存在。
- 旧批处理的4条失败检查迁移为新入口的实际行为：只读计划、依赖失败即停、含空格路径、快捷方式往返/重复安装、拒绝覆盖他人链接、错误展示、位置恢复、安全参数与源码包等；保留Shell入口合同和原进程归属检查，不加skip/xfail。定向82 passed，最终全量1878 passed /0 failed /1 skipped /0 errors；15包覆盖86.29%（8029/9305），门槛86%。原1866/4/1保留其历史身份，本轮不把缺失文件复原后判绿。
- README和页面断连/设置提示改用统一入口；打包不再生成指向失效批处理的包装。README保持199行；原生成STATUS未手填。入口实测不等于新增对战证据，不改变旧T32/E2、全种族专项与Medium长期稳定性边界。证据：`artifacts/desktop-entry-20261031-201216/REPORT.md`。
