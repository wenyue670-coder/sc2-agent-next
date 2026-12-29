/* SC2 HUD - shared chat/voice logic with the cockpit, compact overlay shell. */

import { fetchJSON } from "./api.js";
import { $, summarize } from "./state.js";
import { buildAlerts, connectionState, formatTypeRef, ownUnits } from "./format.js";
import { createVoiceController, speak } from "./voice.js";

// Catalog names, fetched once: the HUD used to announce "正被 terran/marine 攻击" (005 U7).
let typeNames = {};
fetchJSON("/api/catalog/names")
  .then((data) => {
    typeNames = (data && data.names) || {};
  })
  .catch((err) => console.debug("catalog names unavailable", err));

async function sendCommand(text) {
  const resultEl = $("hud-result");
  resultEl.textContent = "发送中...";
  try {
    const result = await fetchJSON("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
    });
    resultEl.textContent = "🎤 " + text + " → " + summarize(result);
    speak(summarize(result));
  } catch (err) {
    resultEl.textContent = "error: " + err.message;
    speak("出错了，请检查网络或后端服务");
  }
}

async function refresh() {
  try {
    // /api/health carries the commands SC2 refused. The cockpit surfaces those (005 U1) while
    // the HUD - the window a player actually watches during a game - did not, so for an overlay
    // player that failure was still invisible. Health is optional: it must never break the poll.
    const health = await fetchJSON("/api/health").catch(() => null);
    const [state, flow] = await Promise.all([fetchJSON("/api/state"), fetchJSON("/api/flow")]);
    const p = (state.players && state.players["0"]) || {};
    // Same rule as the cockpit: demo data is never reported as online (005 U2).
    const conn = connectionState(state);
    $("hud-status").textContent = conn.demo ? "演示数据" : conn.label;
    $("hud-status").title = conn.detail || "";
    $("hud-time").textContent = state.game_time != null ? Number(state.game_time).toFixed(1) + "s" : "-";
    $("hud-min").textContent = p.minerals ?? "-";
    $("hud-gas").textContent = p.vespene ?? "-";
    $("hud-supply").textContent = p.supply_used != null ? `${p.supply_used}/${p.supply_cap}` : "-";
    $("hud-units").textContent = ownUnits(state).length;

    // Combat alert first (it is time critical), then the trust alerts the cockpit already shows.
    const events = (flow && flow.events) || {};
    const underAttack = Object.values(events.units || {}).some((names) => names.includes("took_damage"));
    const lines = [];
    if (underAttack) {
      const sources = Object.values(events.damage_sources || {}).flat();
      const who = [...new Set(sources)].map((s) => formatTypeRef(s, typeNames)).join("、") || "敌人";
      lines.push(`⚠️ 交战中：正被 ${who} 攻击`);
    }
    buildAlerts({ state, health }).forEach((a) => lines.push(a.kind === "apply-error" ? "⚠️ " + a.text : a.text));
    const alert = $("hud-alert");
    if (lines.length) {
      alert.textContent = lines.join(" ｜ ");
      alert.title = lines.join("\n");
      alert.classList.add("visible");
    } else {
      alert.classList.remove("visible");
      alert.title = "";
    }
  } catch (err) {
    $("hud-status").textContent = "离线";
  }
}

document.querySelectorAll("[data-cmd]").forEach((btn) => {
  btn.addEventListener("click", () => sendCommand(btn.dataset.cmd));
});

let shutdownArmed = false;
let shutdownTimer = null;

function resetShutdown() {
  shutdownArmed = false;
  if (shutdownTimer) clearTimeout(shutdownTimer);
  shutdownTimer = null;
  $("hud-shutdown").textContent = "⏻";
  $("hud-shutdown").title = "退出整个 Agent 服务（连点两次确认）";
}

$("hud-close").addEventListener("click", () => {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.close_window) {
    window.pywebview.api.close_window();
  } else if (window.close) {
    window.close();
  } else {
    $("hud-result").textContent = "当前不是悬浮窗环境，请直接关闭浏览器标签页";
  }
});

$("hud-shutdown").addEventListener("click", async () => {
  if (!shutdownArmed) {
    shutdownArmed = true;
    $("hud-shutdown").textContent = "再点确认";
    $("hud-shutdown").title = "再点一次确认退出整个 Agent 服务";
    $("hud-result").textContent = "再点一次确认退出服务（5 秒后自动取消）";
    shutdownTimer = setTimeout(resetShutdown, 5000);
    return;
  }
  resetShutdown();
  try {
    const result = await fetchJSON("/api/shutdown", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: true }),
    });

    $("hud-result").textContent = result.ok ? "正在退出..." : "退出失败: " + (result.error || "unknown");
  } catch (err) {
    $("hud-result").textContent = "退出失败: " + err.message;
  }
});

$("hud-input").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && $("hud-input").value.trim()) {
    sendCommand($("hud-input").value.trim());
    $("hud-input").value = "";
  }
});

createVoiceController({
  button: $("hud-voice"),
  input: $("hud-input"),
  form: null,
  result: $("hud-result"),
  asrMode: $("hud-asr-mode"),
  onFinal: (text) => sendCommand(text),
});

function tick() {
  // A hidden overlay must not keep polling the game every second (Q5).
  if (!document.hidden) refresh();
}

refresh();
setInterval(tick, 1000);
