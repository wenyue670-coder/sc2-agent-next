/* Tactics workbench: generate, edit, and apply tactical scripts. */

import { fetchJSON } from "./api.js";
import { $, uiState } from "./state.js";

export function initTactics() {
  window.addEventListener("sc2-session-change", () => {
    $("tactics-output").value = "";
    $("tactics-status").textContent = "";
  });
  $("tactics-generate").addEventListener("click", async () => {
    const description = $("tactics-description").value.trim();
    if (!description) {
      $("tactics-status").textContent = "请先输入战术描述";
      return;
    }
    try {
      const result = await fetchJSON("/api/tactics/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ description, race: $("tactics-race").value }),
      });
      if (result.ok) {
        $("tactics-output").value = JSON.stringify(result.strategy, null, 2);
        $("tactics-status").textContent = "生成成功，可直接编辑后应用";
      } else {
        $("tactics-status").textContent = "生成失败: " + (result.error || "unknown");
      }
    } catch (err) {
      $("tactics-status").textContent = "生成失败: " + err.message;
    }
  });

  $("tactics-edit").addEventListener("click", async () => {
    let strategy;
    try {
      strategy = JSON.parse($("tactics-output").value);
    } catch (err) {
      $("tactics-status").textContent = "请先生成或粘贴一个 JSON 战术脚本";
      return;
    }
    const description = $("tactics-description").value.trim();
    if (!description) {
      $("tactics-status").textContent = "请输入编辑要求，例如：把 min_units 改成 8";
      return;
    }
    try {
      const result = await fetchJSON("/api/tactics/edit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ description, strategy, race: $("tactics-race").value }),
      });
      if (result.ok) {
        $("tactics-output").value = JSON.stringify(result.strategy, null, 2);
        $("tactics-status").textContent = "编辑完成，可继续编辑或应用";
      } else {
        $("tactics-status").textContent = "编辑失败: " + (result.error || "unknown");
      }
    } catch (err) {
      $("tactics-status").textContent = "编辑失败: " + err.message;
    }
  });

  $("tactics-apply").addEventListener("click", async () => {
    let strategy;
    try {
      strategy = JSON.parse($("tactics-output").value);
    } catch (err) {
      $("tactics-status").textContent = "JSON 格式错误: " + err.message;
      return;
    }
    const group = (uiState.latestFlow.groups && uiState.latestFlow.groups[0] && uiState.latestFlow.groups[0].group_id) || "main_group";
    try {
      const result = await fetchJSON("/api/tactics/apply", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ strategy, instance_id: "custom", group_id: group }),
      });
      $("tactics-status").textContent = result.ok
        ? "已应用并启用: " + (result.strategy_ref || "custom")
        : "应用失败: " + JSON.stringify(result.errors || result.error || "unknown");
    } catch (err) {
      $("tactics-status").textContent = "应用失败: " + err.message;
    }
  });
}
