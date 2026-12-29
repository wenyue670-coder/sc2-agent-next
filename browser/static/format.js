/* Pure cockpit decision/formatting helpers (005 U1/U2).

   Everything here is a pure function: no imports, no DOM, no fetch.  That is deliberate.
   The two questions this module answers - "is what I am looking at real?" and "did the game
   refuse a command I sent?" - were answered nowhere before, so they were unverifiable.  As
   pure functions they are asserted in tests/frontend/format.test.mjs instead of eyeballed.

   Keep this file import-free: the test loads it as a standalone ES module.
*/

/** /api/state marks synthetic payloads with this source (api/app.py). */
export const DEMO_SOURCE = "fake";

/** Friendly-unit metrics must not count neutral resources or visible enemies. */
export function ownUnits(state) {
  return (state?.units || []).filter((unit) => (unit.owner ?? 0) === 0);
}

/** True when the API served a synthetic snapshot instead of a real game. */
export function isDemoState(state) {
  return Boolean(state && state.source === DEMO_SOURCE);
}

/** The game-start failure the backend chose to publish, or "" when there is none.

    run.py used to only print the failure to its console, so the browser kept showing demo
    numbers as if nothing had happened. */
export function stateError(state) {
  const message = state && state.error;
  return typeof message === "string" && message ? message : "";
}

/** Connectivity plus provenance in one place.

    A null state means the request itself failed.  A reachable API with no game is NOT
    "online": claiming online while the guidance bar says offline is what confused players.
*/
export function connectionState(state) {
  if (!state) {
    return {
      online: false,
      demo: false,
      kind: "offline",
      label: "离线",
      detail: "读不到 /api/state：后端没起来或已退出",
    };
  }
  if (stateError(state)) {
    return {
      online: true,
      demo: false,
      kind: "offline",
      label: "启动失败",
      detail: stateError(state),
    };
  }
  if (isDemoState(state)) {
    return {
      online: true,
      demo: true,
      kind: "waiting",
      label: "未连对局",
      detail: "后端可访问，但没有真实对局；页面数字来自内置演示数据",
    };
  }
  if (state.running === false) {
    return {
      online: true,
      demo: false,
      kind: "waiting",
      label: "未开局",
      detail: "后端可访问，对局尚未开始或已结束",
    };
  }
  return { online: true, demo: false, kind: "online", label: "在线", detail: "已连上真实对局" };
}

/** Format the tail of /api/health apply_errors, newest first.

    Shape comes from driver/real_game_port.py::_report_apply_error:
    {intent_id, kind, type_ref, unit_refs, reason, game_time}.
*/
export function formatApplyErrors(errors, limit = 3) {
  const list = Array.isArray(errors) ? errors : [];
  const tail = list.slice(-Math.max(0, limit));
  const out = [];
  for (let i = tail.length - 1; i >= 0; i -= 1) {
    const err = tail[i] || {};
    const at = Number.isFinite(Number(err.game_time)) ? Number(err.game_time).toFixed(1) + "s" : null;
    const kind = err.kind ? String(err.kind) : "指令";
    const units = Array.isArray(err.unit_refs) && err.unit_refs.length ? err.unit_refs.length + " 个单位" : null;
    const reason = err.reason ? String(err.reason) : "未生效";
    const displayReasons = {
      "builder start overlaps observed ground footprint; bounded retry waits for movement": "建造工人起点受阻，等待走出建筑或矿区占地后重试",
      "no placeable reachable depot site; bounded retry waits for local conditions": "附近没有可建且可达的补给站位置，等待局部条件变化后重试",
    };
    const head = [at ? "[" + at + "]" : null, kind, units].filter(Boolean).join(" ");
    out.push({ text: head + " → " + (displayReasons[reason] || reason), reason, kind });
  }
  return out;
}

/** Stable signature so the same failure is not toasted on every poll. */
export function applyErrorSignature(errors) {
  const list = Array.isArray(errors) ? errors : [];
  if (!list.length) return "";
  const last = list[list.length - 1] || {};
  return [list.length, last.game_time, last.kind, last.reason].join("|");
}

/** Alert strip content, derived from a state snapshot plus /api/health. */
export function buildAlerts({ state, health } = {}) {
  const alerts = [];
  const failure = stateError(state);
  if (failure) {
    alerts.push({ kind: "error", text: "游戏没有启动成功：" + failure });
  }
  if (isDemoState(state)) {
    alerts.push({
      kind: "demo",
      text: "演示数据：当前没有连上真实对局，下面的数字来自内置示例，不是你的游戏",
    });
  }
  const formatted = formatApplyErrors(health && health.apply_errors);
  if (formatted.length) {
    const reported = Number(health && health.apply_error_count);
    const total = Number.isFinite(reported) ? reported : formatted.length;
    const head =
      total > formatted.length
        ? "累计 " + total + " 条指令未执行（含本地检查），最近 " + formatted.length + " 条："
        : "指令未执行（含本地检查）：";
    alerts.push({ kind: "apply-error", text: head + formatted.map((e) => e.text).join("；") });
  }
  return alerts;
}
/** Chat/command result to one human sentence (005 U6).

    Branch order is the whole point: the flow-patch path sets result.ok = edit.ok AND puts the
    real reasons in result.edit.errors (api/app.py). Checking ok === false first returned the
    generic 操作失败 and made the specific validation errors unreachable, so a player whose
    strategy switch failed could never learn why. Specific detail outranks the generic fallback.
*/
export function summarizeResult(result) {
  if (!result) return "没有响应";
  if (result.edit && result.edit.ok === false) {
    const detail = (result.edit.errors || []).join("; ");
    return "指令没有通过校验" + (detail ? "：" + detail : "");
  }
  if (result.ok === false) return result.reply || result.error || result.runtime?.error || "操作失败";
  if (result.reply) return result.reply;
  if (result.action === "preview") return "待确认，尚未执行";
  if (result.action === "chat") return result.reply || "好的";
  if (result.action === "tactics_generate") return "已生成战术脚本，请到战术页查看/应用";
  if (result.action === "tactics_edit") return "已按你的要求修改战术脚本";
  if (result.action === "tactics_apply") return result.apply && result.apply.ok ? "已应用并启用战术脚本" : "应用失败";
  if (result.action === "flow_patch") return "好的，已经切换策略";
  // Prefer what the runtime actually did ("好的，训练枪兵") over the generic sentence:
  // the player needs to know WHICH unit a bare 造兵 turned into.
  if (result.action === "runtime_op") {
    const runtime = result.runtime || {};
    return runtime.message || "好的，已经执行操作";
  }
  if (result.action === "look") return "好的，已经查看";
  if (result.action === "not_supported") return result.reason || "这个指令暂时还不支持";
  if (result.action === "rejected" || result.errors) return "没听懂，请再说一次";
  return "收到";
}

/** Plan apply outcome (005 U5).

    "Executed 0 suggestions" is not a success: the player pressed 应用 and nothing ran. It must
    not be reported with a green toast, and result.ok must not be ignored.
*/
export function describePlanApply(result) {
  if (!result) return { level: "error", text: "应用失败：没有响应" };
  if (result.ok === false) {
    if (result.status === "unknown") {
      return { level: "error", text: "结果未确认，请先核对订单。" + (result.error || "") };
    }
    if (result.status !== "partial") {
      return { level: "error", text: "应用失败：" + (result.error || "后端拒绝了这次应用") };
    }
  }
  const applied = Array.isArray(result.applied) ? result.applied : [];
  if (!applied.length) {
    return { level: "info", text: "没有可应用的建议：这次没有任何动作被执行（建议先点\"生成建议\"或换一个说法）" };
  }
  const failed = applied.filter((item) => item && item.result && item.result.ok === false);
  if (failed.length) {
    const reasons = failed.map((item) => (item.kind || "动作") + ": " + ((item.result && item.result.error) || "失败")).join("；");
    return {
      level: "error",
      text: "共 " + applied.length + " 条，受理 " + (applied.length - failed.length) + " 条，未确认或未受理 " + failed.length + " 条。" + reasons,
    };
  }
  return { level: "success", text: "已受理 " + applied.length + " 条建议。" +
    applied.map((item) => item.result?.message || "").filter(Boolean).join("。") };
}

/** Macro toggle outcome (005 U8).

    A failed POST used to leave the checkbox where the player put it while the status text said
    已关闭 - control and label contradicting each other. On failure the checkbox rolls back to
    what the server still believes, which is the value before this change event.
*/
export function describeMacroOutcome(result, requested) {
  const confirmed = result && typeof result.enabled === "boolean" && result.ok !== false;
  if (!confirmed) {
    const previous = !requested;
    const reason = (result && (result.error || (result.ok === false ? "后端拒绝" : null))) || "无法确认后端状态";
    return {
      level: "error",
      enabled: previous,
      status: previous ? "已开启" : "已关闭",
      text: "自动运营切换失败：" + reason,
    };
  }
  return {
    level: "success",
    enabled: result.enabled,
    status: result.enabled ? "已开启" : "已关闭",
    text: result.enabled ? "已开启最小自动运营" : "已关闭最小自动运营",
  };
}
/** Service-mode game status (005 U4/U10).

    /api/game/start|stop|status only work in resident service mode (ADR-0034). The cockpit used
    to call start and nothing else: no status, no stop, no race - and in single-process mode the
    button looked usable and only failed on click. This turns the status payload into the three
    things the UI needs: what to say, and whether each button can do anything.
*/
export function describeGameStatus(status) {
  if (!status) {
    return { kind: "unknown", canStart: false, canStop: false, text: "读不到对局状态（/api/game/status 无响应）" };
  }
  if (status.service !== true) {
    return {
      kind: "no-service",
      canStart: false,
      canStop: false,
      text: "当前是单进程模式：网页不能开局/换图/停止。用 python main.py play --service 启动常驻服务后即可（ADR-0034）",
    };
  }
  const frames = Number(status.frames);
  if (status.running) {
    const seen = Number.isFinite(frames) && frames > 0 ? "，已收到 " + frames + " 帧" : "";
    return { kind: "running", canStart: false, canStop: true, text: "对局进行中" + seen };
  }
  if (status.error) {
    return { kind: "failed", canStart: true, canStop: false, text: "上一局失败：" + status.error };
  }
  if (status.finished) {
    return { kind: "finished", canStart: true, canStop: false, text: "上一局已结束，可以再开一局" };
  }
  return { kind: "idle", canStart: true, canStop: false, text: "常驻服务就绪，可以开局" };
}
/** Event names shown to players (005 U7).

    runtime/event_source.py defines a closed set of English constants and the cockpit rendered
    them raw, so a Chinese player saw enemy_lost / took_damage / engagement_started as-is.
    The constants stay English (they are the contract); only the presentation is translated.
*/
export const EVENT_LABELS = {
  took_damage: "受到伤害",
  unit_lost: "损失单位",
  order_completed: "指令完成",
  engaged: "交战中",
  engagement_started: "刚开始交战",
  enemy_lost: "击杀敌方单位",
  enemy_entered_vision: "发现敌方单位",
  user_cancel: "玩家明确取消",
  unit_taken_over: "单位交还玩家，其余继续",
};

export function formatEventName(name) {
  const key = String(name || "");
  return EVENT_LABELS[key] || key;
}

/** type_ref to something readable, using catalog names when the cockpit has them.

    Falls back to the bare id: an unknown type must stay visible, not become a blank.
*/
export function formatTypeRef(typeRef, names) {
  const key = String(typeRef || "");
  if (!key) return "";
  const label = names && names[key];
  return label ? label : key;
}

/** Projection warnings to Chinese lines (005 U12).

    Two kinds arrive: supply blocks and named model gaps (ADR-0036). A model gap means the
    projection knows it is wrong there, which the reader must see rather than a tidy curve.
*/
export function formatProjectionWarnings(warnings) {
  const list = Array.isArray(warnings) ? warnings : [];
  return list.map((raw) => {
    const text = String(raw || "");
    const supply = text.match(/^supply blocked at ([0-9.]+)$/);
    if (supply) return { kind: "supply", text: "补给受阻（约 " + supply[1] + "s）" };
    const gap = text.match(/^model gap: ([a-z_]+)/);
    if (gap) {
      const known = {
        warp_gate_warp_in_times_unknown: "折跃门冷却缺数据：此后神族 gateway 系单位的投影时长偏慢",
      };
      return { kind: "model-gap", text: known[gap[1]] || ("模型缺口：" + gap[1]) };
    }
    return { kind: "other", text };
  });
}

/** Which planned buildings are worth drawing on the map, and where.

    The projection reports every build it intends to start over the horizon. Two of those
    are not drawable: one with no placement (the plan had no site) and one whose time has
    already passed (it is a real building now, drawn from the live state). Showing either
    would put a building on the map that is not going to appear there.
*/
export function plannedBuildingsToDraw(planned, gameTime) {
  const now = Number.isFinite(gameTime) ? gameTime : 0;
  const list = Array.isArray(planned) ? planned : [];
  return list
    .filter((item) => item && item.placement && Number.isFinite(item.placement.x) && Number.isFinite(item.placement.y))
    .filter((item) => Number(item.time) > now)
    .map((item) => ({
      typeRef: String(item.type_ref || ""),
      x: Number(item.placement.x),
      y: Number(item.placement.y),
      size: Math.max(1, Number(item.placement.size) || 1),
      etaSeconds: Math.max(0, Math.round(Number(item.time) - now)),
    }));
}

/** Cluster centres to draw, tagged by side.

    The pipeline sends own and enemy clusters separately because merging them answers the
    wrong question. Keeping them separate here too means the canvas never has to guess,
    and a malformed centre is dropped rather than drawn at the origin - (0,0) is a real
    corner of the map, and a phantom army sitting in it is worse than a missing one.
*/
export function clustersToDraw(clusters) {
  const out = [];
  const sides = [["own", clusters && clusters.own], ["enemy", clusters && clusters.enemy]];
  for (const [side, list] of sides) {
    if (!Array.isArray(list)) continue;
    for (const c of list) {
      if (!c || !Number.isFinite(c.x) || !Number.isFinite(c.y)) continue;
      out.push({ side, x: Number(c.x), y: Number(c.y) });
    }
  }
  return out;
}

/** Flatten a compiled flow graph into rows the Flow panel can draw.

    Each row is a step plus the edges leaving it, so a reader can see not just which step
    is active but which branches exist and where each one goes. The edge matching the
    strategy's last exit is marked, because 'why did it leave that step' is the question
    the panel previously could not answer at all.
*/
export function flowGraphRows(graph, activeStep, lastExit) {
  if (!graph || !Array.isArray(graph.steps)) return [];
  const edges = Array.isArray(graph.edges) ? graph.edges : [];
  const exitReason = lastExit && lastExit.reason ? String(lastExit.reason) : null;
  const exitKind = lastExit && lastExit.kind ? String(lastExit.kind) : null;
  return graph.steps.map((step) => {
    const id = String(step && step.step_id ? step.step_id : step);
    const outgoing = edges
      .filter((e) => e && String(e.from) === id)
      .map((e) => ({
        to: String(e.to == null ? '' : e.to),
        kind: String(e.kind == null ? '' : e.kind),
        reason: String(e.reason == null ? '' : e.reason),
        taken: Boolean(exitReason && String(e.reason) === exitReason) ||
               Boolean(!exitReason && exitKind && String(e.kind) === exitKind),
      }));
    return {
      stepId: id,
      active: id === String(activeStep == null ? '' : activeStep),
      initial: id === String(graph.initial_step == null ? '' : graph.initial_step),
      edges: outgoing,
    };
  });
}

/** Layer labels that admit when a layer has nothing to draw.

    A toggle you can switch on that then paints nothing is indistinguishable from a broken
    one - 005 spent a whole round removing controls like that. The data-driven overlays
    (planned buildings, unit clusters) can legitimately be empty, so the count says so
    instead of leaving the player to wonder.
*/
/* 图层旁边那行小字。空不是故障，但必须说出来——否则"打开开关什么也没变"和
   "这个开关坏了"在玩家眼里长得一模一样。文案是纯的，所以在这里，可以被断言。 */
/* 概览页折叠面板的初始状态：窄屏展开所有卡片 = 滚三屏，所以只留
   "当前执行"常开，其余收进 summary，玩家点一下就能看。宽屏保持全部展开。
   这是纯决策函数——窗口宽度进来，一个布尔出去。 */
export function collapsibleStartsOpen(width) {
  return (Number(width) || 0) >= 720;
}

export function layerCountLabel(count) {
  const n = Number(count) || 0;
  return n > 0 ? ` (${n})` : "（暂无）";
}

export function layerCounts(state, projection) {
  const clusters = (state && state.clusters) || {};
  const own = Array.isArray(clusters.own) ? clusters.own.length : 0;
  const enemy = Array.isArray(clusters.enemy) ? clusters.enemy.length : 0;
  const planned = projection && Array.isArray(projection.planned_buildings)
    ? projection.planned_buildings.length
    : 0;
  return { planned, clusters: own + enemy };
}


/* /api/state 的前端契约：后端每次发帧，形状必须落在这个表里。
   Python 侧 tests/frontend/test_state_contract.py 会解析这份源码做双向校验：
   后端负载必须含这些字段；前端访问的顶层字段必须都在这张表里。
   改任何一边都要先改这里——契约是双向锁，不是备忘录。 */
export const STATE_CONTRACT = {
  top: ["running", "seq", "game_time", "tick", "players", "units", "buildings",
        "upgrades", "map_layers", "clusters", "flow", "result"],
  unit: ["unit_ref", "type_ref", "owner", "pos", "hp", "hp_max", "progress", "production", "flags", "orders"],
  building: ["building_ref", "type_ref", "owner", "placement", "hp", "hp_max", "progress", "production", "flags",
             "assigned_harvesters", "ideal_harvesters"],
  map_layer: ["width", "height", "cells"],
};

/* 校验一个 state 对象是否符合契约。返回缺失字段列表（空数组 = 符合）。
   只查存在性，不查类型——类型错误是另一类问题，这里先锁形状。 */
export function missingStateFields(state) {
  if (!state || typeof state !== "object") return ["(不是对象)"];
  const missing = STATE_CONTRACT.top.filter((key) => !(key in state));
  for (const u of state.units || []) {
    for (const key of STATE_CONTRACT.unit) if (!(key in u)) missing.push("unit." + key);
  }
  for (const b of state.buildings || []) {
    for (const key of STATE_CONTRACT.building) if (!(key in b)) missing.push("building." + key);
  }
  return missing;
}



export function formatBattleDecision(decision) {
  const reasons = {
    probe_unseen: "敌情不足，向前侦察", advantage: "准备进攻",
    assemble_against_observed_force: "已见敌军较强，等待补兵",
    local_force_disadvantage: "局部战力不足，撤回整备",
    regroup_reinforcements: "合并后方增援", defend_home: "基地受袭，优先回防",
    reinforce_after_losses: "上一波重损，扩大规模后再战", assemble_wave: "等待部队集结",
  };
  const wave = Number(decision?.required_wave);
  const suffix = Number.isFinite(wave) && wave > 0 ? `（目标 ${Math.min(60, Math.ceil(wave))} 人）` : "";
  const objectives = {
    search_deferred: "部分区域暂未查明，保留稍后复查",
    search_unseen: "补查实际视野中尚未揭开的区域",
    focus_observed_contact: "锁定当前可见接触，确认交战",
    pursue_visible_economy: "接近当前已见的敌方经济目标",
    retarget_observed: "转向已知敌方经济点", search_visible_empty: "原目标区域可见为空，继续探查",
    search_unconfirmed: "目标尚未确认，转向下一处侦察", search_stalled_unknown: "前往地标受阻，改查其他位置",
    search_exhausted: "本轮地标暂时查完，等待新敌情", observing_empty: "观察目标区域，准备转场",
    observing_unknown: "正在确认目标情况",
    observing_noncombat: "目标附近仅见非武装飞行单位，短暂观察",
    search_noncombat: "保留敌情，转查其他目标",
  };
  const field = decision?.field;
  const urgent = ["defend_home", "local_force_disadvantage"].includes(decision?.reason);
  if (field?.phase === "attack" && !urgent) {
    const main = objectives[decision.objective_status];
    const objective = field.site === "visible" ? "接近可见敌方建筑" :
      field.site === "memory" ? "复核建筑旧址" : main;
    const summary = [objective || (decision.local_enemy_power ? "前线接敌" : "主力推进")];
    for (const [name, count] of [["编组", field.front], ["增援途中", field.reinforcing],
      ["侦察", field.scouting], ["返回", field.returning], ["滞后归队", field.lagging]]) {
      if (Number.isInteger(count) && count > 0) summary.push(name + " " + count + " 人");
    }
    return summary.join(" · ");
  }
  const searching = ["advantage", "probe_unseen", "reinforce_forward"].includes(decision?.reason);
  return ((searching && objectives[decision?.objective_status]) || reasons[decision?.reason] || "正在评估局势") + suffix;
}
