/* Shared UI state, small DOM helpers, and dashboard rendering for the cockpit. */

import { refreshDirectiveContext } from "./directive-preview.js";
import { fetchJSON } from "./api.js";
import {
  applyErrorSignature,
  buildAlerts,
  connectionState,
  formatEventName,
  formatBattleDecision,
  formatProjectionWarnings,
  formatTypeRef,
  clustersToDraw,
  flowGraphRows,
  layerCountLabel,
  layerCounts,
  missingStateFields,
  ownUnits,
  plannedBuildingsToDraw,
} from "./format.js";

export const uiState = {
  latestFlow: { groups: [] },
  directAction: "move",
  mapView: null,
  geometry: null,
  lastGeometryFetchAt: 0,
  lastApplyErrorSignature: "",
  // type_ref -> Chinese name, fetched once so events/units are not shown as raw ids (005 U7).
  typeNames: {},
  // /api/state 契约告警去重：缺哪个字段只叫一次，别每一帧刷控制台。
  _warnedContractFields: new Set(),
  _refreshInFlight: false,
};

/** Minimal HTML escape: alert text carries backend strings (refusal reasons). */
export function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export const $ = (id) => document.getElementById(id);

export function toast(message, type = "info") {
  let container = document.querySelector(".toast-container");
  if (!container) {
    container = document.createElement("div");
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const el = document.createElement("div");
  el.className = "toast " + type;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

export function appendChat(text, isUser) {
  const history = $("chat-history");
  if (!history) return;
  const el = document.createElement("div");
  el.className = "chat-msg " + (isUser ? "user" : "bot");
  el.textContent = text;
  history.appendChild(el);
  history.scrollTop = history.scrollHeight;
}

export async function refreshLLMStatus() {
  try {
    const data = await fetchJSON("/api/setup/status");
    const el = $("llm-status");
    if (el) {
      let label = "本地模式";
      let detail = "未配置 API Key，快捷指令可用；生成/编辑战术和复杂闲聊需要 LLM";
      if (data.llm_configured) {
        label = "LLM 已启用";
        detail = "当前进程已加载 API Key，自然语言/生成/编辑会走大模型";
      } else if (data.llm_requires_restart) {
        label = "本地模式（已保存待重启）";
        detail = "已保存 API Key，但当前进程未加载；退出并重新打开指挥舱后生效";
      }
      el.textContent = label;
      el.className = "badge " + (data.llm_configured ? "online" : "");
      el.title = detail;
    }
  } catch (err) {
    console.error("llm status error", err);
  }
}

/** Show connectivity AND provenance. Takes the object from connectionState(), not a bool:
    "reachable API" and "connected to a real game" are different facts and used to disagree
    on screen (badge said 在线 while the guidance bar said 离线). */
export function setStatus(conn) {
  const el = $("connection-status");
  if (el) {
    el.textContent = conn.label;
    el.className = "badge " + conn.kind;
    el.title = conn.detail || "";
  }
  const demo = $("data-source");
  if (demo) {
    demo.hidden = !conn.demo;
    demo.title = conn.detail || "";
  }
}

/** Render the alert strip: demo-data notice and commands the game refused (005 U1/U2). */
export function renderAlerts(state, health) {
  const alerts = buildAlerts({ state, health });
  const el = $("alert-strip");
  if (el) {
    el.innerHTML = alerts.map((a) => `<div class="alert ${a.kind}">${escapeHtml(a.text)}</div>`).join("");
    el.hidden = alerts.length === 0;
  }
  // Toast once per new failure, not on every poll.
  const signature = applyErrorSignature(health && health.apply_errors);
  if (signature && signature !== uiState.lastApplyErrorSignature) {
    uiState.lastApplyErrorSignature = signature;
    toast("有指令未执行，详情见顶部提示条", "error");
  }
  return alerts;
}

export function renderState(data) {
  const p = (data.players && data.players["0"]) || {};
  const units = ownUnits(data);
  $("minerals").textContent = p.minerals ?? "-";
  $("vespene").textContent = p.vespene ?? "-";
  $("supply").textContent = p.supply_used != null ? `${p.supply_used}/${p.supply_cap}` : "-";
  $("unit-count").textContent = units.length;
  $("game-time").textContent = data.game_time != null ? Number(data.game_time).toFixed(1) + "s" : "-";

  const buildings = (data.buildings || []).filter((building) => (building.owner ?? 0) === 0);

  const unitCounts = {};
  units.forEach((u) => { unitCounts[u.type_ref] = (unitCounts[u.type_ref] || 0) + 1; });
  $("unit-summary").innerHTML = Object.entries(unitCounts).map(([k, v]) =>
    `<span class="chip">${escapeHtml(k)} <b>${Number(v)}</b></span>`
  ).join("") || "<span class='chip'>无</span>";

  const buildingCounts = {};
  buildings.forEach((b) => { buildingCounts[b.type_ref] = (buildingCounts[b.type_ref] || 0) + 1; });
  $("building-summary").innerHTML = Object.entries(buildingCounts).map(([k, v]) =>
    `<span class="chip">${escapeHtml(k)} <b>${Number(v)}</b></span>`
  ).join("") || "<span class='chip'>无</span>";

  const queueItems = [];
  buildings.forEach((b) => {
    const queue = (b.production && b.production.queue) || [];
    queue.forEach((item) => {
      const name = typeof item === "string" ? item : (item.ability || "?");
      queueItems.push(`<span class="chip" title="${escapeHtml(b.type_ref)}">${escapeHtml(name)}</span>`);
    });
  });
  $("production-queue").innerHTML = queueItems.join("") || "<span class='chip'>无</span>";

  renderProductionLanes(data);
}

export function renderProductionLanes(state) {
  const el = $("production-lanes");
  if (!el) return;
  const buildings = (state.buildings || []).filter((b) => b.owner === 0);
  const lanes = buildings
    .filter((b) => (b.production && (b.production.queue || []).length) || (b.progress != null && b.progress < 1))
    .map((b) => {
      const queue = (b.production && b.production.queue) || [];
      const pct = b.progress == null ? 100 : Math.round(Math.max(0, Math.min(1, b.progress)) * 100);
      const queueNames = queue.map((item) => (typeof item === "string" ? item : item.ability || "?")).join(" → ");
      return `
        <div class="lane">
          <div class="lane-head">
            <span class="name">${escapeHtml(b.type_ref)}</span>
            <span class="muted">${escapeHtml(queueNames) || "建造中"}</span>
          </div>
          <div class="progress"><div class="progress-fill" style="width:${pct}%"></div></div>
        </div>`;
    });
  el.innerHTML = lanes.join("") || "<span class='chip'>没有在建建筑或生产队列</span>";
}

export function drawSeries(ctx, points, color, w, h, dash = false) {
  if (!points || points.length < 2) return;
  const values = points.map(([, v]) => v);
  const max = Math.max(...values, 1);
  const min = Math.min(...values, 0);
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  if (dash) ctx.setLineDash([6, 4]);
  ctx.beginPath();
  points.forEach(([t, v], i) => {
    const x = (i / (points.length - 1)) * (w - 20) + 10;
    const y = h - 20 - ((v - min) / (max - min || 1)) * (h - 40);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
  ctx.restore();
}

export function drawHistory(history, projection) {
  const canvas = $("chart");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const w = canvas.width, h = canvas.height;
  drawSeries(ctx, history.minerals, "#58a6ff", w, h);
  drawSeries(ctx, history.vespene, "#3fb950", w, h);
  drawSeries(ctx, history.supply_used, "#f85149", w, h);
  drawSeries(ctx, history.supply_cap, "#8b98a9", w, h);
  if (projection) {
    drawSeries(ctx, projection.minerals, "#bc8cff", w, h, true);
    drawSeries(ctx, projection.supply_used, "#ffa198", w, h, true);
  }
}

export function drawMap(state, flow, projection) {
  const canvas = $("map-canvas");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const buildings = state.buildings || [];
  const units = state.units || [];
  const geometry = uiState.geometry;

  // View bounds: the real playable area when we have it, otherwise fit the visible
  // entities. Fitting to entities made grid layers (creep/power) draw at wrong places.
  let minX, minY, maxX, maxY;
  const pa = geometry && geometry.playable_area;
  if (pa && pa.tl && pa.br) {
    minX = pa.tl.x; minY = pa.tl.y; maxX = pa.br.x; maxY = pa.br.y;
  } else if (geometry && geometry.map_size) {
    minX = 0; minY = 0; maxX = geometry.map_size.width; maxY = geometry.map_size.height;
  } else {
    minX = Infinity; minY = Infinity; maxX = -Infinity; maxY = -Infinity;
    buildings.forEach((b) => {
      const tl = b.placement && b.placement.tl;
      const br = b.placement && b.placement.br;
      if (tl) { minX = Math.min(minX, tl.x); minY = Math.min(minY, tl.y); maxX = Math.max(maxX, tl.x); maxY = Math.max(maxY, tl.y); }
      if (br) { maxX = Math.max(maxX, br.x); maxY = Math.max(maxY, br.y); }
    });
    units.forEach((u) => {
      if (u.pos) { minX = Math.min(minX, u.pos.x); minY = Math.min(minY, u.pos.y); maxX = Math.max(maxX, u.pos.x); maxY = Math.max(maxY, u.pos.y); }
    });
    if (!isFinite(minX)) { minX = 0; minY = 0; maxX = 100; maxY = 100; }
  }

  const pad = 24;
  const scale = Math.min((canvas.width - pad * 2) / (maxX - minX || 1), (canvas.height - pad * 2) / (maxY - minY || 1));
  const ox = pad - minX * scale;
  const oy = canvas.height - pad + minY * scale;
  uiState.mapView = { minX, minY, maxX, maxY, scale, ox, oy };
  const sx = (x) => ox + x * scale;
  const sy = (y) => oy - y * scale;
  const checked = (id) => { const el = $(id); return !el || el.checked; };

  // Playable area outline.
  if (pa) {
    ctx.strokeStyle = "rgba(139,152,169,0.35)";
    ctx.lineWidth = 1;
    ctx.strokeRect(sx(minX), sy(maxY), (maxX - minX) * scale, (maxY - minY) * scale);
  }

  // Grid backdrop.
  ctx.strokeStyle = "rgba(255,255,255,0.04)";
  ctx.lineWidth = 1;
  for (let i = 0; i < 8; i++) {
    const x = (canvas.width / 8) * i;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, canvas.height); ctx.stroke();
    const y = (canvas.height / 8) * i;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(canvas.width, y); ctx.stroke();
  }

  // Named regions derived from the geometry (main/natural/ramp/enemy bases).
  if (checked("layer-regions") && geometry && geometry.regions) {
    geometry.regions.forEach((r) => {
      if (!r.tl || !r.br) return;
      ctx.fillStyle = "rgba(188,140,255,0.06)";
      ctx.strokeStyle = "rgba(188,140,255,0.35)";
      ctx.fillRect(sx(r.tl.x), sy(r.br.y + 1), (r.br.x - r.tl.x + 1) * scale, (r.br.y - r.tl.y + 1) * scale);
      ctx.strokeRect(sx(r.tl.x), sy(r.br.y + 1), (r.br.x - r.tl.x + 1) * scale, (r.br.y - r.tl.y + 1) * scale);
      if (r.center) {
        ctx.fillStyle = "rgba(188,140,255,0.9)";
        ctx.font = "10px sans-serif";
        ctx.fillText(r.region_id || "", sx(r.center.x) - 14, sy(r.center.y) - 4);
      }
    });
  }

  // Minerals and geysers.
  if (checked("layer-minerals") && geometry) {
    (geometry.mineral_fields || []).forEach((m) => {
      ctx.fillStyle = "#58a6ff";
      ctx.fillRect(sx(m.x) - 3, sy(m.y) - 3, 6, 6);
    });
    (geometry.vespene_geysers || []).forEach((g) => {
      ctx.fillStyle = "#3fb950";
      ctx.beginPath();
      ctx.arc(sx(g.x), sy(g.y), 5, 0, Math.PI * 2);
      ctx.fill();
    });
  }

  // Start locations: ours and the enemy's.
  if (checked("layer-spawns") && geometry) {
    if (geometry.player_start_location) {
      const p = geometry.player_start_location;
      ctx.strokeStyle = "#3fb950";
      ctx.lineWidth = 2;
      ctx.strokeRect(sx(p.x) - 6, sy(p.y) - 6, 12, 12);
      ctx.fillStyle = "#3fb950";
      ctx.font = "10px sans-serif";
      ctx.fillText("我方出生点", sx(p.x) + 8, sy(p.y) - 6);
    }
    (geometry.start_locations || []).forEach((p) => {
      ctx.strokeStyle = "#f85149";
      ctx.lineWidth = 2;
      ctx.strokeRect(sx(p.x) - 6, sy(p.y) - 6, 12, 12);
    });
  }

  buildings.forEach((b) => {
    const tl = b.placement && b.placement.tl;
    const br = b.placement && b.placement.br;
    if (!tl || !br) return;
    const x = sx(tl.x), y = sy(br.y + 1), w = (br.x - tl.x + 1) * scale, h = (br.y - tl.y + 1) * scale;
    ctx.fillStyle = "rgba(88,166,255,0.55)";
    ctx.strokeStyle = "#58a6ff";
    ctx.fillRect(x, y, w, h);
    ctx.strokeRect(x, y, w, h);
  });

  // Tactical lines: where each strategy's latest action is pointing (params.target).
  const tacticalTargets = [];
  ((flow && flow.strategies) || []).forEach((s) => {
    (s.last_actions || []).forEach((action) => {
      const target = action.params && action.params.target;
      if (target && typeof target === "object" && target.x != null && target.y != null) {
        tacticalTargets.push({ target, kind: action.action || "move_to" });
      }
    });
  });

  // Units: attack/damaged units get highlighted so "who is fighting" is visible at a glance.
  const damaged = new Set(Object.keys((flow && flow.events && flow.events.units) || {}));
  units.forEach((u) => {
    if (!u.pos) return;
    ctx.beginPath();
    ctx.arc(sx(u.pos.x), sy(u.pos.y), u.owner === 0 ? 4 : 3, 0, Math.PI * 2);
    ctx.fillStyle = u.owner === 0 ? "#3fb950" : "#f85149";
    ctx.fill();
    ctx.strokeStyle = damaged.has(u.unit_ref) ? "#ffa198" : "rgba(63,185,80,0.6)";
    ctx.lineWidth = damaged.has(u.unit_ref) ? 2 : 1;
    ctx.stroke();
  });

  if (checked("layer-tactical")) {
    const flowGroups = (flow && flow.groups) || [];
    tacticalTargets.forEach(({ target, kind }) => {
      // Anchor the line at the centroid of the first group that has units.
      const group = flowGroups.find((g) => (g.leased_units || []).length) || {};
      const refs = new Set(group.leased_units || []);
      const pts = units.filter((u) => refs.has(u.unit_ref)).map((u) => u.pos);
      if (!pts.length) return;
      const cx = pts.reduce((s, p) => s + p.x, 0) / pts.length;
      const cy = pts.reduce((s, p) => s + p.y, 0) / pts.length;
      ctx.beginPath();
      ctx.moveTo(sx(cx), sy(cy));
      ctx.lineTo(sx(target.x), sy(target.y));
      ctx.strokeStyle = kind === "attack_move_to" ? "rgba(248,81,73,0.7)" : "rgba(88,166,255,0.7)";
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
    });
  }

  // Flow group centers.
  const flowGroups = (flow && flow.groups) || [];
  flowGroups.forEach((g) => {
    const refs = new Set(g.leased_units || []);
    const pts = units.filter((u) => refs.has(u.unit_ref)).map((u) => u.pos);
    if (!pts.length) return;
    const cx = pts.reduce((s, p) => s + p.x, 0) / pts.length;
    const cy = pts.reduce((s, p) => s + p.y, 0) / pts.length;
    ctx.beginPath();
    ctx.arc(sx(cx), sy(cy), 8, 0, Math.PI * 2);
    ctx.strokeStyle = "#bc8cff";
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = "#bc8cff";
    ctx.font = "11px sans-serif";
    ctx.fillText(g.group_id, sx(cx) + 10, sy(cy) - 8);
  });

  // Where units are massing, our side and theirs in their own colours. Workers are already
  // excluded upstream, so a ring here means an army rather than a mineral line.
  if (checked("layer-clusters")) {
    clustersToDraw(state.clusters).forEach((c) => {
      ctx.beginPath();
      ctx.arc(sx(c.x), sy(c.y), 14, 0, Math.PI * 2);
      ctx.strokeStyle = c.side === "own" ? "rgba(63,185,80,0.55)" : "rgba(248,81,73,0.65)";
      ctx.lineWidth = 2;
      ctx.stroke();
    });
  }

  // Buildings the projection intends to start but that do not exist yet: dashed, so they
  // can never be mistaken for something already on the map.
  if (checked("layer-planned") && projection) {
    const planned = plannedBuildingsToDraw(projection.planned_buildings, state.game_time);
    ctx.setLineDash([4, 3]);
    planned.forEach((b) => {
      const w = b.size * scale, h = b.size * scale;
      ctx.strokeStyle = "rgba(210,153,34,0.9)";
      ctx.lineWidth = 1.5;
      ctx.strokeRect(sx(b.x), sy(b.y + b.size), w, h);
      ctx.fillStyle = "rgba(210,153,34,0.15)";
      ctx.fillRect(sx(b.x), sy(b.y + b.size), w, h);
    });
    ctx.setLineDash([]);
    if (planned.length) {
      const first = planned[0];
      ctx.fillStyle = "rgba(210,153,34,0.95)";
      ctx.font = "10px sans-serif";
      ctx.fillText(`计划 ${first.typeRef.split("/").pop()} +${first.etaSeconds}s`, sx(first.x), sy(first.y) - 4);
    }
  }

  // Map layer overlays (grid-aligned, now that the view uses the real playable area).
  const layers = state.map_layers || {};
  // 每个图层顺带数一下自己有多少格数据：开关打开却毫无变化时，界面必须能说出
  // 是"这局没有这种数据"还是"这个开关坏了"——两者在玩家眼里长得一模一样。
  const setLayerCount = (elementId, count) => {
    const el = $(elementId);
    if (el) el.textContent = layerCountLabel(count);
  };
  const drawLayer = (layerId, color) => {
    const layer = layers[layerId];
    const chk = $(`layer-${layerId}`);
    let cells = 0;
    if (layer && layer.cells) {
      layer.cells.forEach((row) => row.forEach((v) => { if (v) cells += 1; }));
    }
    setLayerCount(`layer-${layerId}-count`, cells);
    if (!layer || !layer.cells || !chk || !chk.checked) return;
    ctx.fillStyle = color;
    layer.cells.forEach((row, y) => {
      row.forEach((v, x) => {
        if (!v) return;
        ctx.fillRect(sx(x), sy(y + 1), Math.max(1, scale), Math.max(1, scale));
      });
    });
  };
  drawLayer("creep", "rgba(188,140,255,0.25)");
  drawLayer("visibility", "rgba(88,166,255,0.12)");
  drawLayer("power", "rgba(63,185,80,0.15)");
  drawLayer("addon_attachment", "rgba(210,153,34,0.25)");

  // Say how much data each optional overlay has, so an empty one reads as "nothing to
  // show" rather than "this switch is broken".
  const counts = layerCounts(state, projection);
  setLayerCount("layer-planned-count", counts.planned);
  setLayerCount("layer-clusters-count", counts.clusters);

  ctx.fillStyle = "#e6edf3";
  ctx.font = "12px sans-serif";
  ctx.fillText(`建筑 ${buildings.length} · 单位 ${units.length}`, 12, 20);
}

/** Render the compiled branch graph: which steps exist, where each branch goes, and
    which edge the strategy actually took last. The panel used to show only the active
    step, so "why did it leave" and "where can it go" were both unanswerable. */
function renderFlowGraph(s) {
  const rows = flowGraphRows(s.graph, s.active_step, s.last_exit);
  if (!rows.length) return "";
  const body = rows.map((r) => {
    const head = (r.initial ? "▶ " : "") + escapeHtml(r.stepId) + (r.active ? " ●" : "");
    const edges = r.edges.length
      ? r.edges.map((e) => '<div class="flow-edge' + (e.taken ? " taken" : "") + '">→ ' + escapeHtml(e.to) +
          ' <i>' + escapeHtml(e.kind) + (e.reason ? "：" + escapeHtml(e.reason) : "") + '</i></div>').join("")
      : '<div class="flow-edge terminal">（终点，无出边）</div>';
    return '<div class="flow-node' + (r.active ? " active" : "") + '"><span class="flow-step">' +
      head + '</span>' + edges + '</div>';
  }).join("");
  return '<div class="flow-graph"><div class="row" style="margin-top:6px"><span>分支图</span></div>' + body + '</div>';
}

export function renderFlow(flow) {
  const strategies = flow.strategies || [];
  const groups = flow.groups || [];
  $("flow-strategies").innerHTML = strategies.map((s) => `
    <div class="flow-item">
      <div class="row">
        <span class="name">${escapeHtml(s.instance_id)}</span>
        <span class="status status-${escapeHtml(s.status)}">${escapeHtml(s.status)}</span>
      </div>
      <div class="row" style="margin-top:6px">
        <span>active_step</span><b>${escapeHtml(s.active_step)}</b>
      </div>
      <div class="row">
        <span>transitions</span><b>${Number(s.step_transition_count) || 0}</b>
      </div>
      ${s.decision ? `<div class="row"><span>作战判断</span><b>${escapeHtml(formatBattleDecision(s.decision))}</b></div>` : ""}
      ${s.last_exit ? `
      <div class="row">
        <span>上次退出</span><b class="danger-text">${escapeHtml(s.last_exit.kind || "")}/${escapeHtml(s.last_exit.reason || "")}</b>
      </div>` : ""}
      ${(s.observed_events || []).length ? `
      <div class="row" style="margin-top:6px">
        <span>事件</span>
        <span class="chip-list">${s.observed_events.map((e) => `<span class="chip event">${escapeHtml(e)}</span>`).join("")}</span>
      </div>` : ""}
      ${renderFlowGraph(s)}
      ${(s.last_actions || []).length ? `
      <div class="row" style="margin-top:6px">
        <span>最近指令</span>
        <span class="chip-list">${s.last_actions.slice(-3).map((a) => {
          const t = a.params && a.params.target;
          const targetText = t && t.x != null ? `→(${Number(t.x).toFixed(0)},${Number(t.y).toFixed(0)})` : "";
          return `<span class="chip action">${escapeHtml(a.action || "?")}${targetText}</span>`;
        }).join("")}</span>
      </div>` : ""}
    </div>
  `).join("") ||
    // 空态只说"没有"，玩家会以为坏了、也不知道下一步。给一条能照做的路径。
    "<div class='chip'>暂无策略 · 去「战术」页生成脚本并应用，或在聊天框直接说「前压」</div>";

  $("flow-groups").innerHTML = groups.map((g) => `
    <div class="flow-item">
      <div class="row">
        <span class="name">${escapeHtml(g.group_id)}</span>
        <span class="status status-${escapeHtml(g.status)}">${escapeHtml(g.status)}</span>
      </div>
      <div class="row">
        <span>单位</span><b>${Object.entries(g.unit_counts || {}).map(([k, v]) => `${escapeHtml(k)}:${Number(v) || 0}`).join(", ") || "空"}</b>
      </div>
    </div>
  `).join("") ||
    "<div class='chip'>暂无兵权组 · 挂载策略后会自动建组，也可以在聊天框说「补兵」</div>";
}

export function renderEvents(flow) {
  const el = $("event-panel");
  if (!el) return;
  const events = flow.events || {};
  const frame = events.frame || [];
  const units = events.units || {};
  const damageSources = events.damage_sources || {};

  if (!frame.length && !Object.keys(units).length) {
    el.innerHTML = "<span class='chip'>本帧没有战斗事件</span>";
    return;
  }
  const frameChips = frame
    .map((name) => `<span class="chip event" title="${escapeHtml(name)}">${escapeHtml(formatEventName(name))}</span>`)
    .join("");
  const unitLines = Object.entries(units).slice(0, 8).map(([ref, names]) => {
    const sources = (damageSources[ref] || []).map((s) => formatTypeRef(s, uiState.typeNames)).join(" + ");
    const labels = names.map(formatEventName).join(" / ");
    return `<div class="event-unit"><b>${escapeHtml(ref)}</b> ${escapeHtml(labels)}${sources ? ` ← 攻击者：${escapeHtml(sources)}` : ""}</div>`;
  }).join("");
  el.innerHTML = `
    <div class="event-frame">${frameChips}</div>
    ${unitLines ? `<div class="event-units">${unitLines}</div>` : ""}
  `;
}

export function updateGuidance(state, flow) {
  const dot = $("guidance-dot");
  const text = $("guidance-text");
  const strategies = (flow && flow.strategies) || [];
  const groups = (flow && flow.groups) || [];
  const events = (flow && flow.events) || {};
  const running = strategies.filter((s) => s.status === "RUNNING");
  const hasUnits = groups.some((g) => (g.leased_units || []).length > 0);
  const damageSources = Object.values(events.damage_sources || {}).flat();
  const underAttack = Object.values(events.units || {}).some((names) => names.includes("took_damage"));

  if (!state || state.running === false) {
    dot.className = "status-dot";
    text.textContent = "离线";
    return;
  }
  if (underAttack) {
    dot.className = "status-dot danger";
    const who = [...new Set(damageSources)].map((s) => formatTypeRef(s, uiState.typeNames)).join("、") || "敌人";
    text.textContent = `⚠️ 交战中：正被 ${who} 攻击`;
  } else if (running.length > 0) {
    dot.className = "status-dot running";
    text.textContent = "战术执行中";
  } else if (hasUnits) {
    dot.className = "status-dot waiting";
    text.textContent = "待命/运营中";
  } else {
    dot.className = "status-dot online";
    text.textContent = "等待兵力";
  }
}

export function renderCurrentStrategy(flow) {
  const strategies = (flow && flow.strategies) || [];
  const groups = (flow && flow.groups) || [];
  const running = strategies.filter((s) => s.status === "RUNNING")[0];
  const card = $("current-strategy");
  if (!card) return;
  if (running) {
    const group = groups.find((g) => g.group_id && g.leased_units && g.leased_units.length > 0);
    card.innerHTML = `
      <div class="row"><span class="name">${escapeHtml(running.instance_id)}</span><span class="status status-${escapeHtml(running.status)}">${escapeHtml(running.status)}</span></div>
      <div class="row" style="margin-top:6px"><span>step</span><b>${escapeHtml(running.active_step)}</b></div>
      <div class="row"><span>部队</span><b>${group ? (group.leased_units || []).length : 0} 单位</b></div>
    `;
  } else {
    card.innerHTML = `<div class="row"><span class="name">暂无战术</span><span class="status status-ready">待命</span></div>`;
  }
}

export function renderHint(flow) {
  const strategies = (flow && flow.strategies) || [];
  const running = strategies.some((s) => s.status === "RUNNING");
  const existing = $("empty-tactic-hint");
  if (running || existing) {
    if (existing && running) existing.remove();
    return;
  }
  const hint = document.createElement("div");
  hint.id = "empty-tactic-hint";
  hint.className = "hint-card";
  hint.innerHTML = `
    <span class="hint-icon">🧭</span>
    <span class="hint-text">还没有挂载 Flow 战术（自动运营不受影响），可以从这里开始</span>
    <button class="btn primary" data-tab-target="tactics">🧩 战术</button>
    <button class="btn" data-tab-target="plan">🗺 规划</button>
  `;
  const overview = $("overview");
  if (overview) overview.insertBefore(hint, overview.firstChild);
}

// summarize lives in format.js as a pure function so its branch order is asserted (005 U6).
export { summarizeResult as summarize } from "./format.js";

export function activateTab(name) {
  document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
  document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
  const tabBtn = document.querySelector(`.tab[data-tab="${name}"]`);
  const panel = $(name);
  if (tabBtn) tabBtn.classList.add("active");
  if (panel) panel.classList.add("active");
}

/** Show what the projection itself says is unreliable (005 U12 / ADR-0036 / T23). */
export function renderProjectionWarnings(projection) {
  const el = $("projection-warnings");
  if (!el) return [];
  const limits = (projection && projection.model_limits) || [];
  const warnings = formatProjectionWarnings([...((projection && projection.warnings) || []), ...limits]);
  // T23: the backend publishes what the projection assumes; the UI only displays those
  // strings. It never recomputes policy or economy. Old payloads without the field keep
  // rendering exactly as before.
  const rawAssumptions = Array.isArray(projection && projection.assumptions) ? projection.assumptions : [];
  const assumptions = rawAssumptions
    .filter((text) => typeof text === "string" && text)
    .map((text) => ({ kind: "assumption", text }));
  const items = [...assumptions, ...warnings];
  el.innerHTML = items.map((w) => `<div class="alert ${w.kind === "supply" ? "demo" : "model-gap"}">${escapeHtml(w.text)}</div>`).join("");
  el.hidden = items.length === 0;
  return items;
}

/** Catalog display names, fetched once: without them the UI shows raw type_refs (005 U7). */
export async function refreshTypeNames() {
  if (Object.keys(uiState.typeNames).length) return;
  try {
    const data = await fetchJSON("/api/catalog/names");
    uiState.typeNames = (data && data.names) || {};
  } catch (err) {
    console.debug("catalog names unavailable", err);
  }
}

export async function refreshMapGeometry() {
  const now = Date.now();
  if (now - uiState.lastGeometryFetchAt < 3000) return;
  uiState.lastGeometryFetchAt = now;
  try {
    const context = await fetchJSON("/api/plan/context");
    if (context.map_geometry) {
      // Regions are derived separately and attached to the geometry for the map painter.
      uiState.geometry = Object.assign({}, context.map_geometry, {
        regions: context.map_geometry.regions || (context.map && context.map.regions) || [],
      });
    } else if (context.map && context.map.regions) {
      uiState.geometry = { regions: context.map.regions };
    }
  } catch (err) {
    // Geometry is an enhancement: a missing endpoint must never break the cockpit.
    console.debug("map geometry unavailable", err);
  }
}

export async function refresh() {
  // One request per second for the whole dashboard (Q5).  An in-flight guard stops a slow
  // response from stacking ticks on top of each other.
  if (uiState._refreshInFlight) return;
  uiState._refreshInFlight = true;
  try {
    const live = await fetchJSON("/api/live");
    const state = live.state;
    const history = live.history || {};
    const projection = live.projection || {};
    const flow = live.flow || { groups: [] };
    const macro = live.macro || { enabled: false };
    const health = live.health || null;
    uiState.latestFlow = flow || { groups: [] };
    // 契约运行时校验：/api/state 缺字段 = 前后端漂移，前端应该在控制台叫出来。
    // 每个缺的字段只告警一次，避免每一帧刷屏。
    for (const missing of missingStateFields(state)) {
      if (!uiState._warnedContractFields.has(missing)) {
        uiState._warnedContractFields.add(missing);
        console.warn("[state-contract] /api/state 缺字段：", missing);
      }
    }
    setStatus(connectionState(state));
    renderAlerts(state, health);
    renderState(state);
    refreshDirectiveContext(state);
    drawHistory(history, projection);
    renderProjectionWarnings(projection);
    drawMap(state, uiState.latestFlow, projection);
    renderFlow(uiState.latestFlow);
    renderEvents(uiState.latestFlow);
    updateGuidance(state, uiState.latestFlow);
    renderCurrentStrategy(uiState.latestFlow);
    renderHint(uiState.latestFlow);
    $("macro-enabled").checked = macro.enabled === true;
    $("macro-status").textContent = macro.enabled ? "已开启" : "已关闭";
  } catch (err) {
    setStatus(connectionState(null));
    renderAlerts(null, null);
    console.error(err);
  } finally {
    uiState._refreshInFlight = false;
  }
  await refreshMapGeometry();
}
