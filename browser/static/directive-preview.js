/* Preview stays independent of the command form. Only an explicit click consumes a server-held draft. */
import { activeSession, fetchJSON } from "./api.js";

const get = (id) => document.getElementById("directive-" + id);
let generation = 0;
let basis = "";
let clock = 0;
let expires = 0;
let last = 0;
let draft = null;
let confirmable = false;
let unitsKey = "";
let pending = false;
let expiryTimer = 0;
let liveTurn = 0;
const post = (method, data) => fetchJSON("/api/directives/" + method, {
  method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)
});
let currentSession = "";
const selected = () => Array.from(get("units").selectedOptions, option => option.value);

function invalidate(message) {
  if (liveTurn && currentSession && currentSession === activeSession()) {
    void post("discard", {turn:liveTurn}).catch(() => {});
  }
  liveTurn = 0;
  confirmable = false;
  get("confirm").hidden = true;
  generation++;
  pending = false;
  get("check").hidden = true;
  draft = null;
  expires = 0;
  clearTimeout(expiryTimer);
  get("status").textContent = message;
  get("body").textContent = "";
  get("send").textContent = "理解这句话";
}

export function refreshDirectiveContext(state) {
  if (!get("send")) return;
  const view = state.directive_shadow;
  get("preview").hidden = !view || view.session_id !== state.session_id;
  const receipts = state.execution_receipts;
  const roles = {家:"守家",工:"护工",矿:"守矿",探:"侦察",压:"施压",停:"暂停",采:"经营",产:"生产"};
  const tasks = Object.entries(view?.live || {}).map(([team, task]) => team + " · " + (roles[task] || task));
  const human = new Set(view?.human || []);
  for (const team of human) tasks.push(team + " · 玩家接管");
  for (const team of view?.paused || []) {
    if (!human.has(team)) tasks.push(team + " · 暂停");
  }
  if (view?.individual?.length) tasks.push("玩家接管 " + view.individual.length + " 人");
  if (view?.awaiting_player_signal) tasks.push("等待玩家口令");
  get("current").textContent = tasks.join("　") || "本局尚未记录分工";
  const counts = receipts?.counts || {};
  get("receipts").textContent = !receipts ? "" : receipts.fault ? "执行回执暂不可用" :
    "本局已提交 " + (counts.submitted || 0) + " 条指令，已拒绝 " + (counts.rejected || 0) + " 条。提交不代表完成。";
  const ok = !!(view && !view.fault && !view.ended && view.session_id === state.session_id &&
    state.running !== false && !state.result && !["fake","error"].includes(state.source));
  const now = Number(state.game_time || 0);
  const stamp = JSON.stringify([state.session_id, view?.version, state.control_revision, ok]);
  const switched = currentSession !== state.session_id;
  if (switched) {
    get("input").value = "";
    get("units").replaceChildren();
    unitsKey = "";
    liveTurn = 0;
    currentSession = state.session_id;
  }
  if (basis !== stamp || now < clock || (expires && now >= expires)) {
    invalidate(ok ? (basis && !switched ? "情况有变化，请重新预览。" : "可以输入开局目标或调整意图。") : "等待有效的本局状态。");
  }
  basis = stamp;
  clock = now;
  get("send").disabled = !ok;
  const own = (state.units || []).filter(u => u.owner === 0 && u.unit_ref);
  const key = JSON.stringify(own.map(u => [u.unit_ref, u.type_ref]));
  if (key !== unitsKey) {
    const before = selected();
    get("units").replaceChildren(...own.map(u => new Option(
      String(u.type_ref || "单位") + " · " + u.unit_ref, u.unit_ref, false, before.includes(u.unit_ref))));
    if (selected().length !== before.length) invalidate("选区成员已变化，请重新选择。");
    unitsKey = key;
  }
}

export function initDirectivePreview() {
  const input = get("input");
  if (!input) return;
  get("units").addEventListener("change", () => invalidate("选区已变化，请重新预览。"));
  get("reset").addEventListener("click", () => {
    input.value = "";
    get("units").selectedIndex = -1;
    invalidate("已清空本地预览。原有任务保持不变。");
  });
  get("send").addEventListener("click", () => submit(false));
  get("check").addEventListener("click", () => submit(true));
  const updateButtons = () => {
    const unavailable = !draft || pending || !!input.value.trim();
    get("check").hidden = unavailable;
    get("confirm").hidden = unavailable || !confirmable;
  };
  input.addEventListener("input", updateButtons);
  get("confirm").addEventListener("click", async () => {
    if (!draft || !confirmable || pending || input.value.trim() || currentSession !== activeSession()) return;
    const token = {turn: liveTurn, draft_id: draft, selected: selected()};
    const request = ++generation;
    clearTimeout(expiryTimer);
    liveTurn = 0;
    confirmable = false;
    draft = null;
    pending = true;
    updateButtons();
    get("status").textContent = "正在核对本局状态…";
    try {
      const result = await post("confirm", token);
      if (request !== generation) return;
      if (!result.ok || !result.memory_write || result.orders_submitted !== false)
        throw new Error("请检查当前分工，未收到可靠的确认结果。");
      invalidate("已更新本局分工，未发出单位命令。");
    } catch (err) {
      if (request === generation) invalidate(err.message || "请先核对本局分工，勿重复提交。");
    }
  });
  async function submit(check) {
    const message = input.value.trim();
    if (check && (message || pending || !draft)) return;
    if ((!check && !message) || !activeSession()) {
      get("status").textContent = "需要有效对局和玩家原话。";
      return;
    }
    const request = ++generation;
    const previous = pending ? null : draft;
    pending = true;
    clearTimeout(expiryTimer);
    expires = 0;
    draft = null;
    last = Math.max(Date.now(), last + 1);
    confirmable = false;
    updateButtons();
    const payload = {turn:last, selected:selected()};
    if (!check) payload.message = message;
    if (previous) payload.draft_id = previous;
    get("status").textContent = "正在理解，原有任务继续。可以输入新指令替换本次请求。";
    get("body").textContent = "";
    get("send").textContent = "重新理解";
    input.value = "";
    liveTurn = last;
    const deadline = Date.now() + 35000;
    const labels = {checked:"已核对原草案",review:"待核对",acknowledged:"已理解确认，仅供核对",question:"仅问询",
      withdrawn:"撤回预览",deferred:"尚未定案，等待",scheduled_preview:"选定方案，暂不启用",clarify:"需要澄清"};
    try {
      let path = check ? "check" : "route";
      let query = payload;
      while (request === generation) {
        const data = await post(path, query);
        if (request !== generation) return;
        if (!data.ok || data.session_id !== activeSession() || data.expires_at <= clock ||
            data.source_turn !== last || (query.ticket && data.ticket !== query.ticket) ||
            data.remaining_ms <= 0 || Date.now() >= deadline) {
          invalidate("预览已经失效。");
          return;
        }
        expires = data.expires_at;
        const provisional = data.phase === "provisional";
        const partial = data.phase === "partial";
        pending = partial || provisional || data.phase === "waiting";
        draft = pending ? null : data.draft_id;
        const label = partial ? "已理解部分任务 · 其余正在复核，暂不可确认" : pending ? (provisional ? "本地初判 · 正在复核，暂不可确认" : "正在核对含义，原任务继续")
          : (data.corrected ? "已修正初判 · " : "") + (labels[data.status] || "需要核对");
        get("status").textContent = label + " · 未写入目标，未发令";
        const details = ["原话　" + data.original, ...data.summary];
        if (data.carried?.length) details.push("沿用上一份预览　" + data.carried.join("、") + "（不延长时限）");
        if (data.retired?.length) details.push("仅撤回提议　" + data.retired.join("、") + "（已生效分工不变）");
        if (data.checks?.length) {
          const marks = {verified:"已核对", pending:"核对中", held:"待说明"};
          details.push("分项进度　" + data.checks.map(c => c.team + " · " + marks[c.state]).join(" ／ "));
        }
        if (partial || data.status === "clarify") details.push(...(data.unresolved || []).map(clause => "待核对　" + clause));
        if (data.effects?.length) details.push(...data.effects);
        if (data.constraints.length) details.push("限制　" + data.constraints.join(" ／ "));
        if (data.preserve.length) details.push("保持原分工　" + data.preserve.join("、"));
        if (data.selected.length) details.push("选区　" + data.selected.join("、"));
        if (data.blocked_reason) details.push(data.blocked_reason);
        get("body").textContent = details.concat(data.issues).join("\n");
        get("send").textContent = pending ? "替换这条指令" : draft ? "继续核对" : "理解这句话";
        confirmable = !!data.can_confirm && data.phase === "final";
        updateButtons();
        clearTimeout(expiryTimer);
        expiryTimer = setTimeout(() => {
          if (request === generation) invalidate("这份预览已过期。");
        }, Math.min(data.remaining_ms, deadline - Date.now()));
        if (!pending) return;
        if (!data.ticket) throw new Error("缺少复核编号。");
        path = "poll";
        query = {turn:payload.turn, ticket:data.ticket};
        await new Promise(resolve => setTimeout(resolve, 100));
      }
    } catch (err) {
      if (request === generation) invalidate(err.message || "未能获得预览，已有任务继续。");
    }
  }
}
