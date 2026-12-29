import { fetchJSON,activeSession } from "../api.js";
import { initReview } from "../review.js";
import { $ } from "./art.js";
import { clock } from "./model.js";

import { decisionClock,minGap,appliedOrder,inForce } from "./decision-time.js";

const maxRounds=6;
const routes={
  recovery:["战损重整","campaign","arbitrate?recover=true"],
  arms:["混编预案","campaign","arbitrate?prepare=true&arms=true"],
  economy:["战役投资","campaign","preview"],
  posture:["临场调度","posture","preview"]
};
export function advisor(ready,record,notify){
  initReview();
  let recentSession="",enabled=false,round=0,session="",epoch=0,next=0,time=0,busy=false,configured=false;
  let schedule=decisionClock(),opportunity={},pending=[],confirmed=0;
  let acceptedCount=0,previews=0,lastEvidence=null,entries=[];
  const button=$("delegate"),history=$("modelHistory"),status=$("modelStatus");
  const valid=token=>enabled&&epoch===token&&session===activeSession()&&ready();
  function display(){
    $("modelSummary").hidden=!round;
    $("roundStats").textContent=(session?"本局委托":"上局委托")+" · 请求 "+round+" · 有效预览 "+previews+" · 接纳 "+acceptedCount+" · 现场确认 "+confirmed;
    $("gameEvidence").hidden=!round||!lastEvidence;
    if(round&&lastEvidence){
      const {at,submitted,echo}=lastEvidence;
      $("gameEvidence").textContent=clock(at)+" 全军累计提交 "+submitted+" 次，游戏回显 "+echo+" 次。包含本地运营及战术指令。";
    }
    button.disabled=!enabled&&(!session||!ready()||!configured||busy||round>=maxRounds);
    button.textContent=enabled?"暂停委托":"委托模型";
    button.setAttribute("aria-pressed",String(enabled));
    $("aiOpen").textContent=enabled?"委托中 "+round+"/"+maxRounds:"AI 研判";
    $("delegateState").textContent=busy?(enabled?"模型研判中，现场继续执行":"等待请求结束，已停止自动提交"):
      round>=maxRounds?"本页本局已达上限":enabled?"已委托 · "+round+"/"+maxRounds+(time<next?" · 下次最早 "+clock(next):" · "+(opportunity.reason||"等待决策机会")):
      "手动确认 · 已用 "+round+"/"+maxRounds+" 次委托";
  }
  function note(title,body,color="cyan"){
    record(title,body,color);
    const row=document.createElement("div");
    row.textContent=clock(time)+"  "+title+" · "+body;
    history.prepend(row);entries.push({at:time,title,body});
    while(history.childElementCount>30)history.lastChild.remove();
  }
  function stop(reason){
    if(enabled){epoch++;enabled=false;if(reason)note("委托暂停",reason,"amber")}
    display();
  }
  function reset(id){
    if(session===id)return;
    epoch++;session=id;enabled=busy=false;time=0;opportunity={};
    if(id&&id!==recentSession){
      recentSession=id;next=round=acceptedCount=previews=confirmed=0;schedule=decisionClock();pending=[];history.replaceChildren();entries=[];lastEvidence=null;
    }
    display();
  }
  $("exportDecisions").addEventListener("click",()=>{
    const data={rounds:round,previews,accepted:acceptedCount,confirmed,allOrders:lastEvidence,entries};
    const blob=new Blob([JSON.stringify(data,null,2)],{type:"application/json"});
    const file=document.createElement("a");
    file.download="sc2-decisions.json";file.href=URL.createObjectURL(blob);
    file.click();setTimeout(()=>URL.revokeObjectURL(file.href),5000);
  });
  button.addEventListener("click",()=>{
    if(enabled)return stop("已提交的安排继续生效，可在下方撤销。");
    if(!configured||!ready()||busy||round>=maxRounds)return;
    if(!$("campaign-apply").hidden||!$("posture-apply").hidden)return notify("请先处理当前待确认方案");
    if(!confirm("在当前对局中，允许模型根据战况自动提交混编、战役投资、战损重整或临场调整？本页本局最多 6 次，可能产生模型费用。可随时暂停。"))return;
    enabled=true;epoch++;display();
  });
  $("sheet").addEventListener("click",e=>{
    const id=e.target.closest("button")?.id||"";
    if(enabled&&/^(posture-|campaign-|directive-confirm|plan-apply|plan-rollback|tactics-apply|plan-map-stop)/.test(id))stop("已切换到手动指挥");
  },true);
  const send=(sid,api,body)=>fetchJSON("/api/"+api,{method:"POST",headers:{"X-SC2-Session":sid,"Content-Type":"application/json"},body:JSON.stringify(body)});
  async function run(candidate){
    const {mode,reason,lead}=candidate,started=time;
    const token=epoch,sid=session,[name,kind,action]=routes[mode];
    schedule.sent(candidate);next=time+minGap;round++;busy=true;display();
    note(name,reason+"。第 "+round+" 次请求，预留 "+lead+" 游戏秒");
    try{
      const draft=await send(sid,kind+"/"+action,{});
      if(!valid(token)||document.hidden){
        if(session===sid)note(name+" · 未提交","页面已暂停，丢弃此次提议","amber");
        return;
      }
      schedule.predict(time-started);
      const answer=draft.reply||draft.error||"未返回可用方案";
      if(!draft.ok||draft.status!=="preview"||!draft.ticket||(["arms","recovery"].includes(mode)&&draft.arbitration!=="model")){
        note(name+" · 未提交",answer,draft.status==="keep"?"cyan":"amber");
        return;
      }
      previews++;display();note(name+" · 模型提议",answer);
      const result=await send(sid,kind+"/apply",{ticket:draft.ticket});
      if(sid!==session||sid!==activeSession())return;
      const accepted=result.ok&&result.status===({arms:"prepared",economy:"armed",recovery:"rebuilding",posture:"armed"})[mode];
      if(accepted){
        acceptedCount++;
        const order=appliedOrder(mode,result);
        if(order?.id)pending.push({mode,order,name});
      }
      note(name+(accepted?" · 已接纳":result.ok===false?" · 已拒绝":" · 未确认"),result.reply||result.error||"请在当前安排中核对",accepted?"green":"amber");
    }catch{
      if(valid(token))stop("请求未完成，请先核对本局安排。");
    }finally{
      if(session===sid){busy=false;if(round>=maxRounds)enabled=false;display()}
    }
  }
  function update(s){
    reset(s.session_id);time=s.game_time;
    schedule.observe(s);opportunity=schedule.pick(s);
    pending=pending.filter(({mode,order,name})=>{
      if(inForce(mode,order,s)){
        confirmed++;
        const detail=mode==="economy"?s.campaign.progress:mode==="arms"?s.campaign.arsenal.label:
          mode==="recovery"?"本波重整已启用":"已观测到实际调度变化";
        note(name+" · 现场确认",detail||"当前对局已启用该预案","green");
        return false;
      }
      if(time>=order.until){note(name+" · 未核实","有效期内未观测到对应安排","amber");return false}
      return true;
    });
    const receipts=s.execution_receipts;
    if(receipts?.session_id===session&&receipts.counts){
      lastEvidence={at:time,submitted:receipts.counts.submitted??0,echo:receipts.counts.native_echo??0};
    }
    display();
    if(!enabled||busy||!ready()||time<next||round>=maxRounds||document.hidden)return;
    if(!$("campaign-apply").hidden||!$("posture-apply").hidden)return stop("等待处理手动方案");
    if(opportunity.mode)void run(opportunity);
  }
  fetchJSON("/api/setup/status").then(data=>{
    configured=!!data.llm_configured;
    status.textContent=configured?"模型已配置":data.llm_requires_restart?"已保存，重启后生效":"当前仅本地规则可用";
    display();
  }).catch(()=>{status.textContent="无法读取模型配置"});
  display();
  return {reset,stop,update};
}
