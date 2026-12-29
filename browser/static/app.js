/* SC2 Agent live cockpit - ES module entry point. */

import { fetchJSON } from "./api.js";
import { collapsibleStartsOpen, describeMacroOutcome } from "./format.js";
import {
  $,
  uiState,
  activateTab,
  summarize,
  toast,
  refresh,
  appendChat,
  refreshLLMStatus,
  refreshTypeNames,
} from "./state.js";
import { initReview } from "./review.js";
import { initTactics } from "./tactics.js";
import { initDirectivePreview } from "./directive-preview.js";
import { initPlanning, refreshGameStatus, refreshPlanContext } from "./planning.js";
import { initVoice, speak } from "./voice.js";

function friendlyError(err) {
  const msg = (err && err.message) || String(err);
  if (msg.includes("Failed to fetch") || msg.includes("NetworkError")) {
    return "无法连接后端服务。请确认服务已启动（桌面或开始菜单中的“SC2 指挥舱”），并检查浏览器地址是否为 http://127.0.0.1:8000";
  }
  return msg;
}

let shutdownArmed = false;
let shutdownTimer = null;

function resetShutdown() {
  shutdownArmed = false;
  if (shutdownTimer) clearTimeout(shutdownTimer);
  shutdownTimer = null;
  const btn = $("shutdown");
  btn.textContent = "⏻ 退出";
  btn.title = "退出整个 Agent 服务（连点两次确认）";
}

/** One positional-command path for both the mouse and the keyboard (005 U11). */
async function sendPositionalCommand(gameX, gameY) {
  const mainGroup = uiState.latestFlow.groups.find((g) => (g.leased_units || []).length) || uiState.latestFlow.groups[0];
  const unitRefs = mainGroup ? mainGroup.leased_units || [] : [];
  if (!unitRefs.length) {
    $("command-result").textContent = "没有可指挥的兵权组单位";
    return;
  }
  try {
    const result = await fetchJSON("/api/command/direct", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ unit_refs: unitRefs, action: uiState.directAction, target: { x: gameX, y: gameY } }),
    });
    const label = uiState.directAction === "attack" ? "攻击" : "移动";
    $("command-result").textContent = result.ok
      ? `已命令 ${result.units || unitRefs.length} 个单位向 (${gameX.toFixed(0)}, ${gameY.toFixed(0)}) ${label}`
      : `指令失败: ${result.error || "unknown"}`;
    toast(result.ok ? `地图指令已下发（${label}）` : `地图指令失败: ${result.error}`, result.ok ? "success" : "error");
  } catch (err) {
    $("command-result").textContent = "地图指令失败: " + friendlyError(err);
    toast("地图指令失败: " + friendlyError(err), "error");
  }
}

$("map-canvas").addEventListener("click", async (ev) => {
  if (!uiState.mapView) return;
  const rect = ev.target.getBoundingClientRect();
  const px = ev.clientX - rect.left;
  const py = ev.clientY - rect.top;
  await sendPositionalCommand(
    (px - uiState.mapView.ox) / uiState.mapView.scale,
    (uiState.mapView.oy - py) / uiState.mapView.scale,
  );
});

// Same order without a mouse: type the coordinates and press 下令 (or Enter in either field).
const sendTypedCommand = async () => {
  const x = Number($("direct-x").value);
  const y = Number($("direct-y").value);
  if (!Number.isFinite(x) || !Number.isFinite(y)) {
    $("command-result").textContent = "请先填写有效的 X / Y 坐标";
    return;
  }
  await sendPositionalCommand(x, y);
};
$("direct-send").addEventListener("click", sendTypedCommand);
["direct-x", "direct-y"].forEach((id) => {
  $(id).addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      sendTypedCommand();
    }
  });
});

document.querySelectorAll("[data-direct-action]").forEach((btn) => {
  btn.addEventListener("click", () => {
    uiState.directAction = btn.dataset.directAction;
    document.querySelectorAll("[data-direct-action]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
  });
});

$("shutdown").addEventListener("click", async () => {
  if (!shutdownArmed) {
    shutdownArmed = true;
    const btn = $("shutdown");
    btn.textContent = "再点确认";
    btn.title = "再点一次确认退出整个 Agent 服务";
    $("command-result").textContent = "再点一次确认退出服务（5 秒后自动取消）";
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

    $("command-result").textContent = result.ok ? "正在退出..." : "退出失败: " + (result.error || "unknown");
  } catch (err) {
    $("command-result").textContent = "退出失败: " + err.message;
  }
});

$("overlay-open").addEventListener("click", async () => {
  const port = Number(location.port || 8000);
  try {
    const result = await fetchJSON("/api/overlay/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ port, click_through: false }),
    });
    $("command-result").textContent = result.ok ? "悬浮窗已打开" : `悬浮窗打开失败: ${result.error || "unknown"}`;
    toast(result.ok ? "悬浮窗已打开" : `悬浮窗打开失败: ${result.error}`, result.ok ? "success" : "error");
  } catch (err) {
    $("command-result").textContent = "overlay error: " + friendlyError(err);
    toast("overlay error: " + friendlyError(err), "error");
  }
});

$("macro-enabled").addEventListener("change", async (ev) => {
  const requested = ev.target.checked;
  const applyOutcome = (outcome, detail) => {
    $("macro-enabled").checked = outcome.enabled;
    $("macro-status").textContent = outcome.status;
    $("command-result").textContent = detail || outcome.text;
    if (outcome.level === "error") toast(detail || outcome.text, "error");
  };
  try {
    const result = await fetchJSON("/api/macro", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: requested }),
    });
    applyOutcome(describeMacroOutcome(result, requested));
  } catch (err) {
    // The server never confirmed the change, so the checkbox must not pretend it happened.
    applyOutcome(describeMacroOutcome(null, requested), "自动运营切换失败：" + friendlyError(err));
  }
});

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    activateTab(btn.dataset.tab);
  });
});

$("command-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const message = $("command-input").value.trim();
  if (!message) return;
  try {
    const result = await fetchJSON("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, quick:true }),
    });
    const summary = summarize(result);
    appendChat(message, true);
    appendChat(summary, false);
    $("command-input").value = "";
    $("command-result").textContent = "🎤 " + message + " → " + summary;
    toast(summary, result.ok === false ? "error" : "success");
    if (result.strategy) {
      $("tactics-output").value = JSON.stringify(result.strategy, null, 2);
      activateTab("tactics");
    }
    speak(summary);
  } catch (err) {
    appendChat(message, true);
    appendChat("出错了: " + friendlyError(err), false);
    $("command-result").textContent = "error: " + friendlyError(err);
    speak("出错了，请检查网络或后端服务");
  }
});

$("chat-selfcheck").addEventListener("click", async () => {
  appendChat("正在自检聊天框/后端/LLM...", false);
  const lines = [];
  try {
    const health = await fetchJSON("/api/health");
    lines.push(`后端 /api/health：${health.status === "ok" ? "正常" : health.status}`);
  } catch (err) {
    lines.push("后端 /api/health：无法访问 - " + friendlyError(err));
  }
  try {
    const setup = await fetchJSON("/api/setup/status");
    lines.push(`LLM 状态：${setup.llm_configured ? "已启用" : setup.llm_requires_restart ? "已保存待重启" : "本地模式（未配置 API Key）"}`);
  } catch (err) {
    lines.push("LLM 状态：无法读取 - " + friendlyError(err));
  }
  try {
    const state = await fetchJSON("/api/state");
    lines.push(`游戏状态：${state.running ? "运行中" : "未运行/等待数据"}`);
  } catch (err) {
    lines.push("游戏状态：无法读取 - " + friendlyError(err));
  }
  try {
    const result = await fetchJSON("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: "你好" }),
    });
    lines.push(`聊天接口 /api/command：可用 → ${summarize(result)}`);
  } catch (err) {
    lines.push("聊天接口 /api/command：调用失败 - " + friendlyError(err));
  }
  appendChat(lines.join("\n"), false);
});

document.querySelectorAll("[data-tab-target]").forEach((btn) => {
  btn.addEventListener("click", () => activateTab(btn.dataset.tabTarget));
});

async function initChatStatus() {
  try {
    const setup = await fetchJSON("/api/setup/status");
    let modeText;
    if (setup.llm_configured) {
      modeText = "模型已启用。可咨询战局、复盘和重新规划。会附带本局偏好与近期对话，可在规划页清空。";
    } else if (setup.llm_requires_restart) {
      modeText = "已保存 LLM 配置但当前进程未加载；重启服务后生效，当前仍可用本地快捷指令。";
    } else {
      modeText = "本地模式。可用短指令和明确的多步任务，例如「先造两个枪兵，等我通知再守家」。";
    }
    appendChat(`系统：后端在线，聊天框可用。${modeText}`, false);
  } catch (err) {
    appendChat("系统：无法连接后端，聊天框暂时无法调用。请确认服务已启动，并检查地址是否为 http://127.0.0.1:8000", false);
  }
}

document.querySelectorAll("[data-quick]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const cmd = btn.dataset.quick;
    try {
      const result = await fetchJSON("/api/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: cmd }),
      });
      const summary = summarize(result);
      appendChat(cmd, true);
      appendChat(summary, false);
      $("command-result").textContent = "⚡ " + cmd + " → " + summary;
      toast(summary, result.ok === false ? "error" : "success");
    } catch (err) {
      appendChat(cmd, true);
      appendChat("快捷指令失败: " + friendlyError(err), false);
      toast("快捷指令失败: " + friendlyError(err), "error");
    }
  });
});

initTactics();
initPlanning();
initDirectivePreview();
initReview();
initVoice();

// 窄屏下概览页的次要面板收进 summary，宽屏全部展开。
// 决策本身（多少宽度算窄）是 format.js 里的纯函数，可以被断言。
document.querySelectorAll("details.card.collapsible").forEach((el) => {
  el.open = collapsibleStartsOpen(window.innerWidth);
});

function fastTick() {
  if (!document.hidden) refresh();
}

function slowTick() {
  if (document.hidden) return;
  refreshPlanContext();
  // Service-mode game status drives the start/stop buttons, so it must not be a one-shot read.
  refreshGameStatus();
  refreshLLMStatus();
}

refresh();
setInterval(fastTick, 1000);
// Three separate 5s timers collapsed into one tick (Q5); hidden tabs poll nothing.
setInterval(slowTick, 5000);
slowTick();
refreshTypeNames();
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    refresh();
    slowTick();
  }
});
initChatStatus();
