// Load the production panel with a tiny DOM and an offline preview service.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";

const nodes = new Map();
const byId = id => {
  if (!nodes.has(id)) nodes.set(id, {
    hidden:false, disabled:false, value:"", textContent:"", selectedOptions:[],
    addEventListener(kind,fn){this[kind]=fn;},
    replaceChildren(...list){this.selectedOptions=list.filter(o => o.selected);}
  });
  return nodes.get(id);
};
const get = k => byId("directive-"+k);
globalThis.document = {getElementById:byId};
globalThis.Option = class { constructor(text,value,d,selected){Object.assign(this,{text,value,selected});} };
let sid="current", canConfirm=false;
const sent=[];
globalThis.stub={
  activeSession:()=>sid,
  fetchJSON:async (url,options)=>{
    const body=JSON.parse(options.body);
    sent.push({url,body});
    if(url.endsWith("/confirm")) return {ok:true,orders_submitted:false,memory_write:true};
    if(url.endsWith("/discard"))return {ok:true};
    assert.ok(url.endsWith("/route"));
    return {ok:true,session_id:sid,source_turn:body.turn,draft_id:"f".repeat(32),
      phase:"final",status:"review",remaining_ms:5000,expires_at:46,
      original:body.message,summary:["<img src=x>"],can_confirm:canConfirm,
      constraints:[],preserve:[],selected:body.selected,issues:[]};
  }
};
const script=(await readFile(new URL("../../browser/static/directive-preview.js",import.meta.url),"utf8"))
  .replace(/^import .*;$/gm,"");
const mod=await import("data:text/javascript;base64,"+Buffer.from("const {activeSession, fetchJSON}=globalThis.stub;\n"+script).toString("base64"));
mod.initDirectivePreview();
const state={session_id:sid,game_time:1,units:[{owner:0,unit_ref:"u",type_ref:"marine"}]};
mod.refreshDirectiveContext(state);
assert.equal(get("preview").hidden,true);
state.directive_shadow={session_id:sid,version:1,live:{"主":"家"}};
mod.refreshDirectiveContext(state);
assert.equal(get("preview").hidden,false);
assert.ok(get("current").textContent.includes("守家"));
const showAssignments = view => {
  mod.refreshDirectiveContext({...state,directive_shadow:{session_id:sid,version:2,...view}});
  return get("current").textContent;
};
assert.equal(showAssignments({live:{},human:["甲"]}), "甲 · 玩家接管");
assert.equal(showAssignments({live:{},paused:["乙"]}), "乙 · 暂停");
assert.equal(showAssignments({live:{"主":"家"},human:["甲"],paused:["乙"],individual:["u"]}),
  "主 · 守家　甲 · 玩家接管　乙 · 暂停　玩家接管 1 人");
assert.equal(showAssignments({live:{},human:["甲"],paused:["甲"]}), "甲 · 玩家接管");
assert.equal(showAssignments({live:{},human:[],paused:[]}), "本局尚未记录分工");
mod.refreshDirectiveContext(state);
const send=async()=>{ get("input").value="主力守家";await get("send").click(); };
await send();
assert.ok(get("confirm").hidden);
assert.ok(get("body").textContent.includes("<img src=x>"));
get("reset").click();
canConfirm=true;
await send();
assert.ok(!get("confirm").hidden);
get("units").selectedOptions=[{value:"u"}];
get("units").change();
assert.ok(get("confirm").hidden);
assert.ok(!sent.some(x=>x.url.endsWith("/confirm")));
await send();
await Promise.all([get("confirm").click(),get("confirm").click()]);
const commits=sent.filter(x=>x.url.endsWith("/confirm"));
assert.equal(commits.length,1);
assert.deepEqual(Object.keys(commits[0].body).sort(),["draft_id","selected","turn"]);
assert.deepEqual(commits[0].body.selected,["u"]);
assert.ok(get("status").textContent.includes("未发出单位命令"));
await send();
sid="different";
mod.refreshDirectiveContext({...state,session_id:sid,directive_shadow:{session_id:sid,version:0}});
assert.ok(get("confirm").hidden);
await get("confirm").click();
assert.equal(sent.filter(x=>x.url.endsWith("/confirm")).length,1);
console.log("directive assertions passed");
