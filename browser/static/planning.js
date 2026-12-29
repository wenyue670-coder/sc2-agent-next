/* Planning workbench: map context, plan generation, apply/rollback/audit. */

import { fetchJSON, activeSession } from "./api.js";
import { $, escapeHtml, toast, activateTab } from "./state.js";
import { showDraft, showProgress, taskRef } from "./mission.js";
import { describeGameStatus, describePlanApply } from "./format.js";

let planContext = null;
let planProposal = null;
let previewRef = null;
let previewSeq = 0;
const appliedPlans = new Map();
const removed = new Set();
let running = null;

function updateMission(task) {
  if (task.session_id !== activeSession() || removed.has(task.plan_id)) return;
  if (task.replaces) {
    removed.add(task.replaces);
    if (appliedPlans.delete(task.replaces)) refreshHistory();
  }
  running = task;
  if (!appliedPlans.has(task.plan_id) && task.status !== "cancelled") {
    appliedPlans.set(task.plan_id, {ref: taskRef(task), title: "多步任务 · " + task.plan_id.slice(0, 6)});
    refreshHistory();
  }
  showProgress($, task);
}

function displayPreview(result) {
  if (result.mission) {
    planProposal = null;
    $("plan-focus").value = "mission";
    showDraft($, result.mission);
  } else {
    renderPlan(result.proposal);
  }
  if (result.plan_id && result.session_id === activeSession()) {
    previewRef = taskRef(result);
    $("plan-apply").disabled = false;
    $("plan-result").textContent = result.mission
      ? "待确认，尚未执行。预览有效期 " + result.mission.max_age + " 游戏秒。"
      : "待确认，尚未执行。";
  } else {
    $("plan-result").textContent = "仅预览。请在当前对局就绪后重新生成。";
  }
}

function invalidatePreview() {
  ++previewSeq;
  previewRef = null;
  $("plan-apply").disabled = true;
}

function refreshHistory() {
  const select = $("plan-history");
  select.replaceChildren(...Array.from(appliedPlans, ([id, plan]) => new Option(plan.title, id)));
  select.hidden = !appliedPlans.size;
  select.selectedIndex = appliedPlans.size - 1;
  $("plan-rollback").disabled = !appliedPlans.size;
}
let gameStatus = null;

/** Poll service-mode game status and reflect it on the buttons (005 U4/U10). */
export async function refreshGameStatus() {
  try {
    gameStatus = await fetchJSON("/api/game/status");
  } catch (err) {
    console.debug("game status unavailable", err);
    gameStatus = null;
  }
  const view = describeGameStatus(gameStatus);
  const label = $("plan-game-status");
  if (label) {
    label.textContent = view.text;
    label.className = view.kind === "failed" ? "danger-text" : "muted";
  }
  const start = $("plan-map-start");
  const stop = $("plan-map-stop");
  if (start) {
    start.disabled = !view.canStart;
    start.title = view.canStart ? "在常驻服务里开一局" : view.text;
  }
  if (stop) {
    stop.disabled = !view.canStop;
    stop.title = view.canStop ? "结束当前对局（终止游戏子进程）" : view.text;
  }
  return view;
}

function drawPlanMap() {
  const canvas = $("plan-canvas");
  if (!canvas || !planContext) return;
  const ctx = canvas.getContext("2d");
  const map = planContext.map || {};
  const geometry = planContext.map_geometry || {};
  const mapSize = geometry.map_size || { width: map.width || 256, height: map.height || 256 };
  const width = mapSize.width || 256;
  const height = mapSize.height || 256;
  const scaleX = canvas.width / width;
  const scaleY = canvas.height / height;
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  // Real pathing grid when available (complex geometry).
  const pathing = geometry.pathing || [];
  if (pathing.length) {
    const step = geometry.pathing_step || 1;
    const cellW = step * scaleX;
    const cellH = step * scaleY;
    pathing.forEach((row, y) => {
      row.forEach((v, x) => {
        if (!v) {
          ctx.fillStyle = "rgba(255,255,255,0.05)";
          ctx.fillRect(x * cellW, y * cellH, cellW, cellH);
        }
      });
    });
  }

  (map.regions || []).forEach((r) => {
    const x = r.tl.x * scaleX;
    const y = (height - r.br.y - 1) * scaleY;
    const w = (r.br.x - r.tl.x + 1) * scaleX;
    const h = (r.br.y - r.tl.y + 1) * scaleY;
    ctx.fillStyle = "rgba(88,166,255,0.18)";
    ctx.strokeStyle = "#58a6ff";
    ctx.fillRect(x, y, w, h);
    ctx.strokeRect(x, y, w, h);
    ctx.fillStyle = "#e6edf3";
    ctx.font = "10px sans-serif";
    ctx.fillText(r.display_name_zh || r.region_id, x + 4, y + 12);
  });

  ((planContext.state && planContext.state.units) || []).forEach((u) => {
    const x = u.x * scaleX;
    const y = (height - u.y) * scaleY;
    ctx.beginPath();
    ctx.arc(x, y, 3, 0, Math.PI * 2);
    ctx.fillStyle = u.owner === 0 ? "#3fb950" : "#f85149";
    ctx.fill();
  });
}

export function renderPlan(proposal) {
  planProposal = proposal;
  const confidence = proposal.confidence != null ? Math.round(proposal.confidence * 100) + "%" : "-";
  $("plan-summary").textContent = `${proposal.summary_zh || "无摘要"}（置信度 ${confidence}）`;
  const tactic = ({ hold_ramp: "驻守反击", bio_push: "步兵前压" })[proposal.tactic_ref] || "不变更当前战术";
  $("plan-summary").textContent += " · " + tactic + "。训练可能自动补建前置设施。撤销仅移除未提交任务及未被替换的本方案策略。";
  $("plan-rationale").innerHTML = (proposal.rationale_zh || []).map((r) =>
    `<div class="flow-item">${escapeHtml(r)}</div>`
  ).join("") || "<div class='chip'>暂无理由</div>";
  const mapActions = (proposal.map_actions || []).map((a) =>
    `<div class="flow-item"><span>🗺 ${escapeHtml(a.label_zh || a.kind)}</span><b>${escapeHtml(a.region_id)}</b></div>`
  ).join("");
  const production = (proposal.production_actions || []).map((a) =>
    `<div class="flow-item"><span>🏭 ${escapeHtml(a.action === "train" ? "训练" : "建造")} × ${Number(a.count || 1)} ${escapeHtml(a.type_ref)}</span><b>${escapeHtml(a.reason || "")}</b></div>`
  ).join("");
  $("plan-production").innerHTML = (mapActions || "<div class='chip'>暂无地图建议</div>") +
    (production || "<div class='chip'>暂无生产建议</div>");
}

export async function refreshPlanContext() {
  try {
    const data = await fetchJSON("/api/plan/context");
    planContext = data;
    const select = $("plan-map-select");
    if (select) {
      // The context refresh rebuilds the options every 5s; without remembering the value,
      // the player's map choice snapped back to the first option (Q5).
      const selected = select.value;
      select.innerHTML = "";
      const maps = data.maps || {};
      Object.entries(maps).forEach(([mode, list]) => {
        list.forEach((m) => {
          const opt = document.createElement("option");
          opt.value = m.path;
          opt.textContent = m.display_name || m.name;
          select.appendChild(opt);
        });
      });
      if (selected && [...select.options].some((opt) => opt.value === selected)) {
        select.value = selected;
      }
    }
    drawPlanMap();
  } catch (err) {
    console.error("plan context error", err);
  }
}

export function initPlanning() {
  $("plan-message").addEventListener("input", invalidatePreview);
  $("plan-focus").addEventListener("change", invalidatePreview);
  window.addEventListener("sc2-session-change", () => {
    invalidatePreview();
    appliedPlans.clear();
    removed.clear();
    running = null;
    showProgress($, null);
    refreshHistory();
    $("plan-summary").textContent = "对局已变化，请重新生成规划。";
    for (const id of ["plan-rationale","plan-production","plan-result"]) $(id).textContent = "";
  });
  window.addEventListener("sc2-mission", ev => updateMission(ev.detail));
  window.addEventListener("sc2-plan-preview", ev => {
    if (ev.detail.plan.session_id !== activeSession()) return;
    invalidatePreview();
    $("plan-message").value = ev.detail.raw || "";
    $("plan-focus").value = "mission";
    displayPreview(ev.detail.plan);
    activateTab("plan");
  });
  $("mission-continue").addEventListener("click", async () => {
    if (!running || running.session_id !== activeSession() || running.status !== "awaiting_signal") return;
    const button = $("mission-continue");
    button.disabled = true;
    try {
      const result = await fetchJSON("/api/plan/continue", {
        method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(taskRef(running)),
      });
      if (result.mission) updateMission(result.mission);
      $("plan-result").textContent = result.message || result.error || "继续结果未知。";
    } catch (err) {
      $("plan-result").textContent = "未确认是否继续。" + err.message;
    } finally {
      button.disabled = false;
    }
  });
  $("plan-generate").addEventListener("click", async () => {
    invalidatePreview();
    const turn = previewSeq;
    try {
      const mode = $("plan-focus").value === "mission" ? "mission" : "standard";
      $("plan-result").textContent = "正在读取战况并生成建议…";
      const result = await fetchJSON("/api/plan/advise", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: $("plan-message").value, mode, focus: mode === "mission" ? "auto" : $("plan-focus").value }),
      });
      if (turn !== previewSeq) return;
      if (result.ok) {
        displayPreview(result);
        toast("规划已生成", "success");
      } else {
        $("plan-result").textContent = result.error || "生成失败，请重新描述目标。";
        toast("规划失败", "error");
      }
    } catch (err) {
      $("plan-result").textContent = "规划失败: " + err.message;
      toast("规划失败", "error");
    }
  });

  $("plan-apply").addEventListener("click", async () => {
    if (!previewRef || previewRef.session_id !== activeSession()) return;
    const ref = previewRef;
    const title = $("plan-focus").selectedOptions[0].text + " · " + ref.plan_id.slice(0, 6);
    invalidatePreview();
    try {
      const result = await fetchJSON("/api/plan/apply", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(ref),
      });
      if (ref.session_id !== activeSession()) return;
      if (result.ok || result.status === "partial" || result.status === "unknown") {
        appliedPlans.set(ref.plan_id, {ref, title});
        refreshHistory();
      }
      if (result.mission) updateMission(result.mission);
      const outcome = result.mission && result.ok
        ? {text: "已受理连续任务。请查看下方步骤进度。", level: "success"} : describePlanApply(result);
      $("plan-result").textContent = outcome.text;
      toast(outcome.text, outcome.level);
      refreshPlanContext();
    } catch (err) {
      if (ref.session_id !== activeSession()) return;
      appliedPlans.set(ref.plan_id, {ref, title: title + "（结果未知）"});
      refreshHistory();
      $("plan-result").textContent = "未确认结果，请先核对任务记录。" + err.message;
    }
  });

  $("plan-map-start").addEventListener("click", async () => {
    const mapPath = $("plan-map-select").value;
    if (!mapPath) {
      $("plan-result").textContent = "请先选择地图";
      return;
    }
    const secondsText = $("plan-game-seconds").value.trim();
    const gameSeconds = secondsText === "" ? null : Number(secondsText);
    if (gameSeconds !== null && (!Number.isSafeInteger(gameSeconds) || gameSeconds <= 0)) {
      $("plan-result").textContent = "游戏秒数请留空（不限时）或填写正整数";
      return;
    }
    const body = { map_name: mapPath, game_seconds: gameSeconds };
    const race = $("plan-race") ? $("plan-race").value : "";
    const strategyRef = $("plan-strategy") ? $("plan-strategy").value : "";
    if (race) body.race = race;
    if (strategyRef) body.strategy_ref = strategyRef;
    try {
      const result = await fetchJSON("/api/game/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (result.ok) {
        $("plan-result").textContent = "已请求开局：" + mapPath + (race ? "（" + race + "）" : "");
        toast("对局启动中", "success");
      } else {
        // Service mode (--service) wires /api/game/*; single-process mode cannot swap maps
        // without a restart (ADR-0034).
        const reason =
          result.error && result.error.indexOf("--service") !== -1
            ? "当前不是常驻服务模式，换地图请重启：python main.py play --service"
            : result.error || JSON.stringify(result);
        $("plan-result").textContent = "开局请求未被接受：" + reason;
        toast("开局失败", "error");
      }
    } catch (err) {
      $("plan-result").textContent = "启动失败: " + err.message;
      toast("地图启动失败", "error");
    }
    await refreshGameStatus();
  });

  $("plan-map-stop").addEventListener("click", async () => {
    try {
      // 带上 JSON body：空 body 的 POST 是"简单请求"，浏览器不预检，跨站页面可以直接停对局。
      const session = gameStatus?.session_id || activeSession();
      const result = await fetchJSON("/api/game/stop", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-SC2-Session": session },
        body: "{}",
      });
      if (result.ok) {
        $("plan-result").textContent = "已请求结束对局";
        toast("对局已停止", "success");
      } else {
        $("plan-result").textContent = "停止失败：" + (result.error || JSON.stringify(result));
        toast("停止失败", "error");
      }
    } catch (err) {
      $("plan-result").textContent = "停止失败: " + err.message;
      toast("停止失败", "error");
    }
    await refreshGameStatus();
  });

  $("plan-rollback").addEventListener("click", async () => {
    const plan = appliedPlans.get($("plan-history").value);
    if (!plan || plan.ref.session_id !== activeSession()) return;
    try {
      const result = await fetchJSON("/api/plan/rollback", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(plan.ref),
      });
      if (plan.ref.session_id !== activeSession()) return;
      $("plan-result").textContent = result.message || result.error || "未确认撤销结果";
      if (result.status === "cancelled" || result.status === "partial") {
        removed.add(plan.ref.plan_id);
        if (running?.plan_id === plan.ref.plan_id) {
          running = null;
          showProgress($, null);
        }
        appliedPlans.delete(plan.ref.plan_id);
        refreshHistory();
      }
    } catch (err) {
      $("plan-result").textContent = "撤销结果未确认。" + err.message;
    }
  });

  $("plan-audit").addEventListener("click", async () => {
    try {
      const result = await fetchJSON("/api/plan/audit");
      const log = result.audit_log || [];
      $("plan-result").textContent = "生产审计共 " + log.length + " 条，处理过撤销的记录共 " + log.filter((x) => x.undo).length + " 条";
      toast("审计已加载", "info");
    } catch (err) {
      $("plan-result").textContent = "审计失败: " + err.message;
      toast("审计失败", "error");
    }
  });
}
