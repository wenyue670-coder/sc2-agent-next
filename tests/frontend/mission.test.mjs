// Load the two shipped modules with the same small DOM seams as the start handler tests.
import { readFile } from "node:fs/promises";
import assert from "node:assert/strict";

const source = name => readFile(new URL("../../browser/static/" + name, import.meta.url), "utf8");
const load = code => import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
const display = await load(await source("mission.js"));
globalThis.window = new EventTarget();
globalThis.Option = class { constructor(text,value) {this.text = text; this.value = value;} };
const elements = new Map();
const $ = id => {
  if (id === "plan-canvas") return null;
  if (!elements.has(id)) elements.set(id, {
    textContent:"", value:"", selectedOptions:[{text:"多步任务"}],
    addEventListener(key, fn){this[key] = fn;},
    replaceChildren(...options){this.value = options.at(-1)?.value;},
  });
  return elements.get(id);
};
const emit = (type,detail) => window.dispatchEvent(Object.assign(new Event(type),{detail}));
const ref = {session_id:"one",plan_id:"abc123",revision:2};
const draft = {...ref,ok:true,mission:{
  source:"model",summary:"<img onerror=bad>",situation:"人口 28/42",max_age:60,timeout:240,
  steps:[{label:"等玩家"},{label:"守家"}],
}};
const active = {...ref,status:"awaiting_signal",message:"请确认",index:0,steps:[
  {label:"等玩家",status:"waiting",detail:"等待指令"}, {label:"守家",status:"pending"},
]};
const actions=[];
let tab;
const fetchJSON=async (url,opts) => {
  if (url.endsWith("context")) return {map:{}};
  actions.push([url,JSON.parse(opts.body)]);
  if (url.endsWith("advise")) return draft;
  if (url.endsWith("apply")) return {ok:true,mission:active};
  if (url.endsWith("continue")) return {ok:true,mission:{...active,status:"running",index:1}};
  if (url.endsWith("rollback")) return {ok:true,status:"cancelled"};
  throw new Error(url);
};
globalThis.seams = {...display, $, fetchJSON, activeSession:()=>"one", activateTab:name=>{tab=name;},
  escapeHtml:x=>x, toast(){}, describeGameStatus(){}, describePlanApply(){}};
const code = (await source("planning.js")).replace(/^import .*;$/gm,"");
const {initPlanning} = await load("const {"+Object.keys(seams).join(",")+"}=globalThis.seams;\n"+code);
initPlanning();
$("plan-focus").value="mission";
$("plan-message").value="等我通知再守家";
await $("plan-generate").click();
assert.equal(actions[0][1].mode,"mission");
assert.equal(actions[0][1].focus,"auto");
assert.match($("plan-summary").textContent, /<img/);
assert.equal($("plan-summary").innerHTML,undefined);
$("plan-message").input();
await $("plan-apply").click();
assert.equal(actions.length,1);
emit("sc2-plan-preview",{raw:"规划：等我通知再守家",plan:draft});
assert.equal(tab,"plan");
assert.equal($("plan-apply").disabled,false);
await $("plan-apply").click();
await $("plan-apply").click();
assert.deepEqual(actions[1],["/api/plan/apply",ref]);
assert.equal(actions.length,2);
assert.equal($("mission-continue").hidden,false);
emit("sc2-session-change");
assert.equal($("mission-live").hidden,true);
emit("sc2-mission",active);
assert.equal($("plan-history").value,ref.plan_id);
assert.match($("mission-steps").textContent,/等待指令/);
await $("mission-continue").click();
assert.deepEqual(actions[2],["/api/plan/continue",ref]);
assert.equal($("mission-continue").hidden,true);
await $("plan-rollback").click();
assert.deepEqual(actions[3],["/api/plan/rollback",ref]);
emit("sc2-mission",active);
assert.equal($("mission-live").hidden,true);
emit("sc2-plan-preview",{plan:{...draft,session_id:"old"}});
assert.equal($("plan-apply").disabled,true);
console.log("mission assertions passed");
