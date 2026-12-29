/* SC2 Agent Next first-run setup wizard */
"use strict";

const $ = (id) => document.getElementById(id);

async function fetchJSON(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) throw new Error(`${url} -> ${res.status}`);
  return res.json();
}

function collect() {
  return {
    sc2_path: $("sc2-path").value.trim(),
    race: $("race").value,
    strategy_ref: $("strategy-ref").value,
    group_type_ref: $("group-type-ref").value.trim(),
    macro_enabled: $("macro-enabled").checked,
    macro_interval: 2.0,
    // Empty means "no limit" (0). Never fall back to 120: saved values now apply at
    // startup, so a stray default would hand the player a timed game they never asked for.
    game_seconds: Number($("game-seconds").value) || 0,
    overlay: $("overlay").checked,
    api_key: $("api-key").value.trim(),
    openai_base_url: $("openai-base-url").value.trim(),
    llm_model: $("llm-model").value.trim(),
  };
}

async function save() {
  const data = collect();
  const result = await fetchJSON("/api/setup/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  return result;
}

function renderStatus(status) {
  const env = status.env || {};
  const lines = [];
  lines.push(env.sc2_exists ? `✅ 星际争霸 II 已找到：${env.sc2_path || "(已设置)"}` : "❌ 未找到星际争霸 II，请填写安装目录或设置 SC2PATH");
  lines.push(env.map_found ? "✅ 已找到可用地图" : "⚠️ 未找到地图（可在 SC2 Maps 目录放置 .SC2Map）");
  if (status.llm_configured) {
    lines.push("✅ 模型可分析战局并生成多步任务。咨询、意图识别和规划会向已配置的服务发送输入和战局摘要，包括资源、双方可见兵力、近期目击、战术与任务进度。咨询、复盘和规划还可能附带近期事件、本局偏好和最多六轮对话。执行前需核对并确认。");
  } else if (status.llm_requires_restart) {
    lines.push("⚠️ LLM 配置已保存，但当前进程未加载：需要重启服务后生效");
  } else {
    lines.push("本地可用「停止进攻」「补人口」「造三个枪兵」等口令，也可查看战况和预览规划。");
  }

  const steps = [];
  if (!env.sc2_exists) {
    steps.push("1. 填写星际争霸 II 安装目录，然后点「保存配置」。");
  } else if (!env.map_found) {
    steps.push("1. 确认 SC2 Maps 目录里有地图；环境已就绪后继续。");
  } else {
    steps.push("1. SC2 环境已就绪。");
  }
  if (status.llm_configured) {
    steps.push("2. 先用自然语言咨询，再单独发送要执行的短指令。");
  } else if (status.llm_requires_restart) {
    steps.push("2. LLM 配置已保存但未生效：重启服务后生效；当前仍可用本地模式。");
  } else {
    steps.push("2. 可选：填写 API Key / Base URL / Model 启用 LLM；不填也能用本地快捷指令。");
  }
  steps.push("3. 点「保存并进入驾驶舱」开始使用。");

  $("env-status").textContent = lines.join("\n");
  $("next-steps").textContent = "下一步：\n" + steps.join("\n");
}

async function init() {
  try {
    const status = await fetchJSON("/api/setup/status");
    const s = status.saved || {};
    $("sc2-path").value = s.sc2_path || status.env.sc2_path || "";
    $("race").value = s.race || "terran";
    $("strategy-ref").value = s.strategy_ref || "";
    $("group-type-ref").value = s.group_type_ref || "terran/scv";
    $("game-seconds").value = s.game_seconds > 0 ? s.game_seconds : "";
    $("macro-enabled").checked = s.macro_enabled === true;
    $("overlay").checked = !!s.overlay;
    // The server never sends the key back. Show a masked hint as a placeholder and keep
    // the field empty: submitting it empty means "keep the stored key".
    const keyField = $("api-key");
    keyField.value = "";
    keyField.placeholder = s.has_api_key ? `已保存 ${s.api_key_masked}（留空即不修改）` : "sk-...";
    $("openai-base-url").value = s.openai_base_url || "";
    $("llm-model").value = s.llm_model || "";
    renderStatus(status);
  } catch (err) {
    $("env-status").textContent = "无法连接后端服务: " + err.message + "\n请确认服务已启动（桌面或开始菜单中的“SC2 指挥舱”）。";
    $("next-steps").textContent = "下一步：先启动服务，再打开本页。";
  }
}

$("save-btn").addEventListener("click", async () => {
  try {
    const result = await save();
    $("save-result").textContent = result.ok ? "配置已保存 ✅" : "保存失败: " + JSON.stringify(result);
    if (result.ok) await init();
  } catch (err) {
    $("save-result").textContent = "保存失败: " + err.message;
  }
});

$("launch-btn").addEventListener("click", async () => {
  try {
    const result = await save();
    if (!result.ok) {
      $("save-result").textContent = "保存失败: " + JSON.stringify(result);
      return;
    }
    $("save-result").textContent = "配置已保存 ✅ 正在进入驾驶舱...";
    setTimeout(() => { location.href = "/"; }, 300);
  } catch (err) {
    $("save-result").textContent = "保存失败: " + err.message;
  }
});

init();
