// Drive the real event wiring. No DOM rendering of user text as HTML.
import { readFile } from "node:fs/promises";
import assert from "node:assert/strict";

const source = name => readFile(new URL("../../browser/static/" + name, import.meta.url), "utf8");
const load = code => import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
globalThis.window = new EventTarget();
if (!globalThis.CustomEvent) globalThis.CustomEvent = class extends Event {
  constructor(type, opts) { super(type); this.detail = opts.detail; }
};
const elements = new Map();
const $ = id => {
  if (!elements.has(id)) elements.set(id, {
    value:"", textContent:"", addEventListener(type,fn) { this[type] = fn; },
  });
  return elements.get(id);
};
const api = await load(await source("api.js"));
const replies = [];
globalThis.reviewSeams = {$, ...api, appendChat:line => replies.push(line)};
const code = (await source("review.js")).replace(/^import .*;$/gm, "");
const {initReview} = await load("const {$, activeSession, fetchJSON, appendChat}=globalThis.reviewSeams;\n"+code);
initReview();
const state = {running:true, session_id:"game", replan_basis:{plan_id:"old"},
  forecast:{summary:"预计 14 秒后触顶",adjustment:"提前准备补给"},
  adaptation:{reason:"基地附近出现敌军",suggestion:"预览守家"},review_events:[{id:1,at:50,detail:"<b>等待</b>"}]};
const change = {reason:"守家", previous:["前压"], retained:["等待"], queued:2, submitted:1, replaces:"old"};
const plan = {ok:true,session_id:"game",mission:{change,steps:[{label:"守家"}],situation:"矿 100",source:"adaptive",summary:"测试"}};
const writes = [];
let finish;
globalThis.fetch = async (url,opts) => {
  if (url === "/api/live") return Response.json({state});
  if (url.startsWith("/api/advice/")) {
    assert.equal(opts.headers.get("X-SC2-Session"),"game");
    return Response.json({status:"ready",reply:"<b>补充</b>"});
  }
  if (url.startsWith("/api/campaign/")) {
    assert.equal(opts.headers.get("X-SC2-Session"),"game");
    const {ticket} = JSON.parse(opts.body);
    if (url.includes("?prepare=true")) {
      assert.equal(ticket,undefined);
      return Response.json({ok:true,status:"preview",ticket:"next",policy:"K",
        reply:(url.includes("arms=true")?"混编":"")+(url.endsWith("use_model=false")?"本地预案":"模型预案"),at:130,max_age:40,generation:0,counter:"HEAVY"});
    }
    if (ticket === "next" && url.endsWith("apply"))
      return Response.json({ok:true,status:"prepared",contingency:{id:"fighting",mode:"K",until:295}});
    if (ticket === "fighting" && url.endsWith("cancel"))
      return Response.json({ok:true,status:"armed",plan:state.campaign.plan});
    if (url.includes("?recover=true")) {
      assert.equal(ticket,undefined);
      return Response.json({ok:true,status:"preview",ticket:"retry",mode:"R",episode:1,
        reply:url.endsWith("use_model=false")?"本地重整建议":"模型重整建议",
        at:130,max_age:38,generation:0,counter:"HEAVY"});
    }
    if (ticket === "retry" && url.endsWith("apply"))
      return Response.json({ok:true,status:"rebuilding",response:{id:"wave",mode:"R",until:200}});
    if (ticket === "wave" && url.endsWith("cancel"))
      return Response.json({ok:true,status:"armed",plan:state.campaign.plan});
    if (url.endsWith("arbitrate")) {
      assert.equal(ticket,undefined);
      return Response.json({ok:true,status:"preview",ticket:"plan",reply:"前线吃紧，先恢复兵力。",
        at:130,max_age:50,generation:0,counter:"HEAVY"});
    }
    if (url.endsWith("preview") || url.endsWith("local")) return Response.json({ok:true,status:"preview",ticket:"plan",reply:"<i>二矿</i>",
      at:130,max_age:50,generation:0,counter:"HEAVY"});
    if (url.endsWith("apply")) {
      assert.equal(ticket,"plan");
      return Response.json({ok:true,status:"armed",plan:{route:"PIERCE",economy:"EXPAND",id:"now",until:390}});
    }
    assert.equal(ticket,"now");
    return Response.json({ok:true,status:"cancelled"});
  }
  if (url.startsWith("/api/posture/")) {
    assert.equal(opts.headers.get("X-SC2-Session"),"game");
    const {ticket} = JSON.parse(opts.body);
    if (url.endsWith("preview")) return Response.json({ok:true,status:"preview",choice:"MASS",ticket:"once",reply:"<b>16人</b>",at:90,duration:100});
    if (url.endsWith("apply")) {
      assert.equal(ticket,"once");
      return Response.json({ok:true,status:"armed",order:{choice:"MASS",id:"order",until:200}});
    }
    assert.equal(ticket,"order");
    return Response.json({ok:true,status:"cancelled"});
  }
  if (url === "/api/command") return Response.json({advice_id:"ticket"});
  if (url === "/api/memory") return Response.json({session_id:"game",preference:"二矿",turns:[{user:"<script>",assistant:"收到"}]});
  assert.equal(opts.headers.get("X-SC2-Session"),"game");
  assert.equal(opts.headers.get("Content-Type"), "application/json");
  writes.push(url);
  if (url === "/api/memory/clear") return Response.json({ok:true});
  assert.equal(url,"/api/plan/replan");
  assert.deepEqual(JSON.parse(opts.body),{message:"守家",plan_id:"old",quick:true});
  if (writes.length > 2) return new Promise(resolve => { finish = () => resolve(Response.json(plan)); });
  return Response.json(plan);
};
const previews = [];
window.addEventListener("sc2-plan-preview",ev => previews.push(ev.detail.plan));
await api.fetchJSON("/api/live");
assert.equal($("posture-preview").disabled,true);
state.command_board={choices:{MASS:"集结"}};
state.game_time=90;
await api.fetchJSON("/api/live");
assert.equal($("posture-preview").disabled,false);
await $("posture-preview").click();
assert.equal($("posture-apply").hidden,false);
assert.equal($("posture-result").innerHTML,undefined);
assert.match($("posture-result").textContent,/<b>16人/);
await $("posture-apply").click();
assert.equal($("posture-cancel").hidden,false);
assert.match($("posture-live").textContent,/扩大集结/);
await $("posture-cancel").click();
assert.equal($("posture-cancel").hidden,true);
await $("posture-preview").click();
state.game_time=130;
await api.fetchJSON("/api/live");
assert.equal($("posture-apply").hidden,true);
assert.equal($("campaign-preview").disabled,true);
assert.equal($("campaign-local").disabled,true);
assert.equal($("campaign-arbitrate").disabled,true);
state.campaign = {available:true, generation:0, counter:"HEAVY", rate:720, declining:true, remaining:590, surplus_seconds:18};
await api.fetchJSON("/api/live");
assert.match($("campaign-live").textContent,/720 矿.*采矿速度下降.*可扩张已 18 秒.*剩余 590 秒/);
await $("campaign-preview").click();
assert.equal($("campaign-apply").hidden,false);
assert.match($("campaign-result").textContent,/<i>二矿/);
state.campaign.counter="AIR";
await api.fetchJSON("/api/live");
assert.equal($("campaign-apply").hidden,true);
state.campaign.counter="HEAVY";
await api.fetchJSON("/api/live");
assert.equal($("campaign-arbitrate").disabled,false);
await $("campaign-arbitrate").click();
assert.match($("campaign-result").textContent,/联合评估.*恢复兵力/);
assert.equal($("campaign-apply").hidden,false);
assert.equal($("campaign-cancel").hidden,true);
await $("campaign-local").click();
assert.match($("campaign-result").textContent,/本地建议/);
await $("campaign-apply").click();
assert.match($("campaign-live").textContent,/混编.*二矿.*390/);
assert.equal($("campaign-recover").hidden,true);
state.campaign.plan = {route:"PIERCE",economy:"EXPAND",id:"now",until:390};
state.campaign.recovery = {id:1,open:true,choices:["R","M"]};
await api.fetchJSON("/api/live");
assert.equal($("campaign-recover-local").hidden,false);
await $("campaign-recover-local").click();
assert.equal($("campaign-result").textContent,"本地重整建议");
state.campaign.recovery.id++;
await api.fetchJSON("/api/live");
assert.equal($("campaign-apply").hidden,true);
state.campaign.recovery.id=1;
await api.fetchJSON("/api/live");
await $("campaign-recover").click();
assert.equal($("campaign-result").textContent,"模型重整建议");
await $("campaign-apply").click();
assert.equal($("campaign-stop-recovery").hidden,false);
assert.equal($("campaign-recover").hidden,true);
assert.match($("campaign-live").textContent,/二矿.*抢补步兵/);
await $("campaign-stop-recovery").click();
assert.equal($("campaign-stop-recovery").hidden,true);
assert.equal($("campaign-cancel").hidden,false);
assert.doesNotMatch($("campaign-live").textContent,/抢补步兵/);
state.campaign.exchange={horizon:6,own_loss:0.35,enemy_loss:0.21};
await api.fetchJSON("/api/live");
assert.match($("campaign-live").textContent,/未来 6 秒.*35%.*21%/);
state.campaign.exchange.uncertain=true;
await api.fetchJSON("/api/live");
assert.match($("campaign-live").textContent,/暂不能判断交战优势/);
assert.doesNotMatch($("campaign-live").textContent,/35%/);
await $("campaign-arms-local").click();
assert.equal($("campaign-result").textContent,"混编本地预案");
await $("campaign-arms").click();
assert.equal($("campaign-result").textContent,"混编模型预案");
await $("campaign-prepare-local").click();
assert.equal($("campaign-result").textContent,"本地预案");
await $("campaign-prepare").click();
assert.equal($("campaign-result").textContent,"模型预案");
assert.equal($("campaign-stop-plan").hidden,true);
await $("campaign-apply").click();
assert.match($("campaign-live").textContent,/二矿.*拉扯.*295/);
await $("campaign-stop-plan").click();
assert.equal($("campaign-stop-plan").hidden,true);
assert.equal($("campaign-cancel").hidden,false);
await $("campaign-cancel").click();
assert.equal($("campaign-cancel").hidden,true);
assert.match($("review-events").textContent,/<b>等待/);
assert.equal($("review-events").innerHTML,undefined);
assert.match($("review-hint").textContent,/基地/);
assert.match($("review-forecast").textContent,/14 秒.*提前准备/);
await api.fetchJSON("/api/command",{method:"POST"});
await new Promise(resolve=>setTimeout(resolve,650));
assert.deepEqual(replies,["<b>补充</b>"]);
$("review-goal").value = "守家";
await $("review-replan").click();
assert.deepEqual(previews,[plan]);
const {showDraft} = await load(await source("mission.js"));
showDraft($,plan.mission);
assert.match($("plan-rationale").textContent,/前压/);
assert.match($("plan-rationale").textContent,/排队 2/);
await $("memory-view").click();
assert.match($("memory-lines").textContent,/二矿/);
assert.equal($("memory-lines").innerHTML,undefined);
$("chat-history").textContent="过往发言";
await $("memory-clear").click();
assert.equal($("chat-history").textContent,"");
assert.doesNotMatch($("memory-lines").textContent,/二矿/);
const pending = $("review-replan").click();
$("review-goal").input();
finish();
await pending;
assert.equal(previews.length,1);
await api.fetchJSON("/api/command",{method:"POST"});
state.running=false;
await api.fetchJSON("/api/live");
assert.equal($("review-replan").disabled,true);
assert.equal($("review-forecast").textContent,"");
await new Promise(resolve=>setTimeout(resolve,650));
assert.equal(replies.length,1);
assert.match($("review-events").textContent,/等待/);
assert.equal($("memory-lines").textContent,"");
assert.equal(writes.includes("/api/plan/apply"),false);
console.log("review assertions passed");
