/* Only server-defined steps are executable. All model text is rendered as text. */

const statusNames = {
  pending: "未开始", running: "进行中", waiting: "等待条件", awaiting_signal: "等待指令",
  activated: "战术已挂载", observed: "条件已满足", completed: "已处理", failed: "执行失败",
  interrupted: "已中止", cancelled: "已撤销", expired: "等待超时",
};

export function taskRef(task) {
  return {session_id: task.session_id, plan_id: task.plan_id, revision: task.revision};
}

export function showDraft($, mission) {
  const source = mission.source === "adaptive" ? "战况建议" : mission.source === "model" ? "模型建议" : "明确指令";
  $("plan-summary").textContent = source + " · " + mission.summary;
  const change = mission.change;
  const notes = change ? [
    "调整原因 · " + change.reason,
    "原步骤 · " + change.previous.join(" → "),
    "保留 · " + (change.retained.join(" → ") || "没有需接续的订单或条件"),
    "当前步骤已提交 " + change.submitted + "，排队 " + change.queued + "。确认前原任务继续。",
    ...(change.active_tactic ? ["旧战术会运行到新战术挂载，请留意进攻中的部队。"] : []),
  ] : [];
  $("plan-rationale").textContent = [...notes, mission.situation].join("\n");
  const lines = mission.steps.map((step, i) => (i + 1) + ". " + step.label);
  lines.push("确认后按顺序推进。训练可能补建前置，切换战术会替换主策略。");
  lines.push("自动步骤每步最多等待 " + mission.timeout + " 游戏秒。手动继续没有倒计时。撤销保留已提交的订单。");
  $("plan-production").textContent = lines.join("\n");
}

export function showProgress($, task) {
  $("mission-live").hidden = !task;
  if (!task) return;
  $("mission-heading").textContent = "任务 " + task.plan_id.slice(0, 6) + " · " +
    (statusNames[task.status] || task.status) + " · " + (task.index + 1) + "/" + task.steps.length;
  $("mission-steps").textContent = task.steps.map((step, i) => {
    const prefix = i === task.index ? "▸ " : "  ";
    const name = statusNames[step.status] || step.status;
    const detail = [step.receipt, step.detail].filter(Boolean).join("  ");
    return prefix + (i + 1) + ". " + step.label + "  [" + name + "]" + (detail ? "\n    " + detail : "");
  }).join("\n");
  $("mission-message").textContent = task.message;
  $("mission-continue").hidden = task.status !== "awaiting_signal";
}
