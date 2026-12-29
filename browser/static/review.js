/* The live poll already carries a bounded timeline. Only explicit user requests call the API. */
import { activeSession, fetchJSON } from "./api.js";
import { $, appendChat } from "./state.js";

function campaignText(order, board) {
  const tech = {WEAPONS:"步兵一攻", PLATING:"步兵一防", PIERCE:"掠夺者混编后升一攻"};
  const indicators = [
    board?.rate ? "约 " + board.rate + " 矿/分" : "",
    board?.declining ? "采矿速度下降" : "",
    board?.surplus_seconds > 0 ? "可扩张已 " + board.surplus_seconds + " 秒" : "",
    board?.remaining != null ? "剩余 " + board.remaining + " 秒" : "",
  ].filter(Boolean).join(" · ");
  if (!order) return board?.available ? ["可评估未来 260 秒的投资顺序。", indicators].filter(Boolean).join(" ") :
    "自适应人族持续进攻中，开启自动运营并有安全的生产基地后可用。";
  return [tech[order.route], order.economy === "EXPAND" ? "经营二矿" : "保持基地数",
    board?.progress, "到第 " + Math.ceil(order.until) + " 秒", indicators].filter(Boolean).join(" · ");
}

function initDecision(kind) {
  const campaign = kind === "campaign";
  const preview = $(kind + "-preview");
  const joint = campaign ? $("campaign-arbitrate") : null;
  const local = campaign ? $("campaign-local") : null;
  const recover = campaign ? $("campaign-recover") : null;
  const rules = campaign ? $("campaign-recover-local") : null;
  const stop = campaign ? $("campaign-stop-recovery") : null;
  const prepare = campaign ? $("campaign-prepare") : null;
  const prepareLocal = campaign ? $("campaign-prepare-local") : null;
  const arms = campaign ? $("campaign-arms") : null;
  const armsLocal = campaign ? $("campaign-arms-local") : null;
  const stopPlan = campaign ? $("campaign-stop-plan") : null;
  const policies = {K:"近战拉扯，远程集火", F:"集火高威胁目标", L:"初见稳阵，遇爆虫拉开"};
  const recoveryNames = {R:"抢补步兵", M:"稳步集结", P:"对抗重甲", W:"恢复矿线"};
  const apply = $(kind + "-apply");
  const cancel = $(kind + "-cancel");
  const result = $(kind + "-result");
  const live = $(kind + "-live");
  const names = {MASS:"扩大集结", LINK:"提前增援", COLUMN:"成批增援", SCOUT:"提前侦察"};
  let order, draft, busy, board;
  function render() {
    preview.disabled = !!busy || (campaign ? !board?.available : !!order || !Object.keys(board?.choices || {}).length);
    if (joint) joint.disabled = preview.disabled;
    if (local) local.disabled = preview.disabled;
    const response = board?.recovery?.active;
    if (campaign) {
      arms.disabled = armsLocal.disabled = prepare.disabled = prepareLocal.disabled = preview.disabled;
      stopPlan.hidden = !board?.contingency;
      stopPlan.disabled = !!busy;
      rules.hidden = recover.hidden = !board?.recovery?.open;
      stop.hidden = !response;
      rules.disabled = recover.disabled = stop.disabled = !!busy;
    }
    apply.hidden = !draft;
    apply.disabled = !!busy;
    cancel.hidden = !order;
    cancel.disabled = !!busy;
    live.textContent = campaign ? campaignText(order,board) : order ? names[order.choice] + " · " +
      (order.effect ? "已改变调度" : "等待现场条件") + " · 最晚到第 " + Math.ceil(order.until) + " 秒" :
      preview.disabled && !busy ? "持续步兵进攻中有可用调整时开放。回防和撤退优先。" : "";
    if (campaign && board?.contingency) {
      const plan = board.contingency;
      live.textContent += " · " + policies[plan.mode] + "，到第 " + Math.ceil(plan.until) + " 秒";
    }
    if (campaign && board?.arsenal?.active && board?.contingency?.route) {
      const a = board.arsenal;
      live.textContent += " · " + a.label + " · 坦克 " + a.tank + "/" + a.targets.tank +
        " · 医疗机 " + a.med + "/" + a.targets.med + " · 攻防 " + a.weapons + "/" + a.armor +
        (a.shield ? " · 战斗盾牌" : "") + (a.stim ? " · 兴奋剂" : "") +
        (a.orbital ? " · 轨道扫描" : " · 等待轨道指挥部");
    }
    if (campaign && board?.exchange?.uncertain) {
      live.textContent += " · 初见敌群或有特殊威胁，暂不能判断交战优势";
    } else if (campaign && board?.exchange) {
      const f = board.exchange;
      live.textContent += " · 预计未来 " + f.horizon + " 秒损失生命值，我方 " +
        Math.round(f.own_loss * 100) + "%，可见敌军 " + Math.round(f.enemy_loss * 100) + "%";
    }
    if (campaign && response) {
      live.textContent += " · 本波" + recoveryNames[response.mode] + "，最晚到第 " + Math.ceil(response.until) + " 秒";
    }
  }
  window.addEventListener("sc2-session-change", () => {
    board = order = draft = busy = null;
    result.textContent = "";
    render();
  });
  window.addEventListener("sc2-review", ({detail:s}) => {
    if (!activeSession() || s.session_id !== activeSession()) return;
    board = campaign ? s.campaign : s.command_board;
    order = campaign ? board?.plan : board?.active;
    const stale = draft && (campaign ?
      !board?.available || board.generation !== draft.generation || board.counter !== draft.counter ||
        (draft.episode != null && (!board.recovery?.open || draft.episode !== board.recovery.id ||
          !board.recovery.choices.includes(draft.mode))) || s.game_time > draft.at + draft.max_age :
      !board?.choices?.[draft.choice] || s.game_time > draft.at + 38);
    if (stale && !busy) {
      draft = null;
      result.textContent = "战况已变化或预览已过期，请重新判断。";
    }
    render();
  });
  async function send(action, ticket) {
    const route = action.split("?")[0];
    if (busy || !activeSession() || (!["preview", "local", "arbitrate"].includes(route) && !ticket)) return;
    const request = busy = {};
    draft = null;
    result.textContent = action === "preview" ? "模型判断中，当前调度继续。" : "正在核对战况…";
    render();
    try {
      const data = await fetchJSON("/api/" + kind + "/" + action, {
        method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({ticket}),
      });
      if (busy !== request) return;
      if (data.ok && data.status === "preview") draft = data;
      if (data.ok && data.status === "armed") order = campaign ? data.plan : data.order;
      if (data.ok && data.status === "cancelled") order = null;
      if (campaign && data.ok && data.status === "prepared") board = {...board, contingency:data.contingency};
      if (campaign && data.ok && action === "cancel" && ticket === board?.contingency?.id) {
        board = {...board, contingency:null};
      }
      if (campaign && data.ok && board?.recovery) {
        if (data.status === "rebuilding") {
          board = {...board, recovery:{...board.recovery, active:data.response, open:false}};
        } else if (action === "cancel" && ticket === board.recovery.active?.id) {
          board = {...board, recovery:{...board.recovery, active:null}};
        }
      }
      const labels = {local:"本地建议", preview:"模型建议", arbitrate:"联合评估"};
      const source = draft && campaign && !draft.mode && !draft.policy ? labels[route] + " · " : "";
      result.textContent = source + (data.reply || data.error || "") + (draft?.duration ? "确认后最多持续 " + draft.duration + " 游戏秒。" : "");
    } catch (e) {
      if (busy === request) result.textContent = "未收到确认，请核对当前调度。" + e.message;
    } finally {
      if (busy === request) {
        busy = null;
        render();
      }
    }
  }
  prepare?.addEventListener("click", () => send("arbitrate?prepare=true"));
  prepareLocal?.addEventListener("click", () => send("arbitrate?prepare=true&use_model=false"));
  arms?.addEventListener("click", () => send("arbitrate?prepare=true&arms=true"));
  armsLocal?.addEventListener("click", () => send("arbitrate?prepare=true&arms=true&use_model=false"));
  stopPlan?.addEventListener("click", () => send("cancel", board?.contingency?.id));
  recover?.addEventListener("click", () => send("arbitrate?recover=true"));
  rules?.addEventListener("click", () => send("arbitrate?recover=true&use_model=false"));
  stop?.addEventListener("click", () => send("cancel", board?.recovery?.active?.id));
  joint?.addEventListener("click", () => send("arbitrate"));
  local?.addEventListener("click", () => send("local"));
  preview.addEventListener("click", () => send("preview"));
  apply.addEventListener("click", () => send("apply", draft?.ticket));
  cancel.addEventListener("click", () => send("cancel", order?.id));
  render();
}

export function initReview() {
  initDecision("posture");
  initDecision("campaign");
  let current = "";
  let version = 0;
  let reads = 0;
  let advice = "";
  let timer;
  function cancelAdvice() {
    advice = "";
    clearTimeout(timer);
  }
  window.addEventListener("sc2-advice", ({detail:key}) => {
    const sid = activeSession();
    if (!sid || !key || key === advice) return;
    cancelAdvice();
    advice = key;
    const valid = () => activeSession() === sid && advice === key;
    const poll = async () => {
      if (!valid()) return;
      try {
        const data = await fetchJSON("/api/advice/" + encodeURIComponent(key), {
          headers:{"X-SC2-Session":sid}, cache:"no-store",
        });
        if (!valid()) return;
        if (data.status === "pending") {
          timer = setTimeout(poll, 750);
          return;
        }
        if (data.reply) appendChat(data.reply, false);
      } catch {
        if (valid()) appendChat("未取到模型补充，保留本地判断。", false);
      }
      if (valid()) cancelAdvice();
    };
    timer = setTimeout(poll, 500);
  });
  const goal = $("review-goal");
  const button = $("review-replan");
  const result = $("review-result");
  const memory = $("memory-lines");
  function resetMemory() {
    cancelAdvice();
    ++reads;
    memory.textContent = "";
    $("chat-history").textContent = "";
  }
  window.addEventListener("sc2-session-change", () => {
    ++version;
    current = "";
    button.disabled = true;
    goal.value = "";
    $("review-events").textContent = "";
    $("review-hint").textContent = "";
    $("review-forecast").textContent = "";
    result.textContent = "";
    resetMemory();
  });
  window.addEventListener("sc2-memory-clear", resetMemory);
  window.addEventListener("sc2-review", ({detail: state}) => {
    if (activeSession() && state.session_id !== activeSession()) return;
    const hint = activeSession() && state.adaptation;
    const forecast = activeSession() && state.forecast;
    $("review-forecast").textContent = [
      forecast?.summary && "短期预测 · " + forecast.summary,
      (forecast?.recent_adjustment || forecast?.adjustment) && "近期调整 · " + (forecast.recent_adjustment || forecast.adjustment),
    ].filter(Boolean).join("。");
    const next = (activeSession() && state.replan_basis?.plan_id) || "";
    if (current !== next) {
      ++version;
      current = next;
      goal.value = "";
      result.textContent = "";
      button.disabled = !current;
    }
    $("review-hint").textContent = hint ? hint.reason + " " + hint.suggestion :
      current ? "可指定新目标，确认前原任务继续。" : "需要活动任务或已挂载的任务战术才能重新规划。";
    $("review-events").textContent = [...state.review_events].reverse()
      .map(e => "#" + e.id + " · " + e.at + " 秒  " + e.detail).join("\n");
  });
  goal.addEventListener("input", () => {
    ++version;
    button.disabled = !current;
    result.textContent = "";
  });
  button.addEventListener("click", async () => {
    if (!current) return;
    const ticket = ++version;
    const message = goal.value.trim();
    button.disabled = true;
    result.textContent = "正在检查任务进度…";
    try {
      const plan = await fetchJSON("/api/plan/replan", {
        method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({plan_id:current, message, quick:true}),
      });
      if (ticket !== version) return;
      if (!plan.ok) throw new Error(plan.error);
      if (plan.session_id !== activeSession() || plan.mission.change.replaces !== current) {
        throw new Error("对局或任务已变化，请重新预览。");
      }
      window.dispatchEvent(new CustomEvent("sc2-plan-preview", {detail:{raw:"重新规划，" + message, plan}}));
      result.textContent = "请核对上方新步骤，点击「确认应用」才会替换。";
      $("plan-summary").scrollIntoView?.({block:"nearest"});
    } catch (error) {
      if (ticket === version) result.textContent = error.message;
    } finally {
      if (ticket === version) button.disabled = !current;
    }
  });
  $("memory-view").addEventListener("click", async () => {
    const ticket = ++reads;
    try {
      const data = await fetchJSON("/api/memory");
      if (ticket !== reads || data.session_id !== activeSession()) return;
      memory.textContent = ["偏好 · " + (data.preference || "尚未设置"),
        ...data.turns.map(t => "你 · " + t.user + "\n助手 · " + t.assistant)].join("\n");
    } catch (error) {
      if (ticket === reads) memory.textContent = error.message;
    }
  });
  $("memory-clear").addEventListener("click", async () => {
    const sid = activeSession();
    try {
      const data = await fetchJSON("/api/memory/clear", {method:"POST", headers:{"Content-Type":"application/json"}, body:"{}"});
      if (!data.ok || !sid || sid !== activeSession()) throw new Error("当前没有进行中的对局。");
      resetMemory();
      memory.textContent = "本局对话记忆已清空。";
    } catch (error) {
      if (sid === activeSession()) memory.textContent = error.message;
    }
  });
}
