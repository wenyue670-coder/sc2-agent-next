import { $, app, find, all, shell, drawings, ico } from "./art.js";
import { Battlefield } from "./battlefield.js";
import { orb } from "./terrain.js";
import { html,clock,refOf,validState,unitName,sortGroups,production,canSend } from "./model.js";
import { fetchJSON,activeSession } from "../api.js";
import { nativeView } from "./native.js";
import { advisor } from "./advisor.js";
import { uiState,refreshTypeNames,appendChat } from "../state.js";
import { connectionState,formatEventName,formatBattleDecision,summarizeResult,describeMacroOutcome } from "../format.js";
import { initDirectivePreview,refreshDirectiveContext } from "../directive-preview.js";
import { initPlanning,refreshGameStatus } from "../planning.js";
import { initTactics } from "../tactics.js";

const field=new Battlefield(pick,pointOrder);
const sheet=$("sheet");
let session="",live=null,owned=new Map(),groups=[],queue=[],choice="",refs=[],log=[],tab="feed",work="",draft=null;
let sending=false,fetching=false,stamp=0,lastSeq=null,lastMove=0,contextTime=0,contextRun=0,noticeTimer,seen=new Set();
const label=u=>unitName(u,uiState.typeNames);
const human=()=>new Set(live?.state?.directive_shadow?.individual||[]);
let startup=null,serviceRun=0,rosterMarkup="",stopped=false;
const ready=()=>!!session&&session===activeSession()&&performance.now()-stamp<5500&&validState(live?.state);
const btn=(act,title,more="")=>'<button type="button" data-act="'+act+'" '+more+'>'+title+'</button>';
const info=s=>'<div class="info">'+html(s)+'</div>';
function notify(text){
  $("notice").textContent=text;$("notice").hidden=false;
  clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>$("notice").hidden=true,3500);
}
function show(key,title){
  work=key;
  $("sheetTitle").textContent=title;
  const tabs=[["plan","任务规划"],["directive","本局指挥"],["advisor","AI 研判"],["tactics","战术脚本"]];
  $("sheetTabs").innerHTML=tabs.some(([k])=>key===k)?tabs.map(([k,v])=>btn(k,v,'aria-pressed="'+(k===key)+'"')).join(""):"";
  for(const node of all("[data-view]"))node.hidden=node.dataset.view!==key;
  if(!sheet.open)sheet.showModal();
  find(".content").scrollTop=0;
}
function details(title,markup){
  $("details").innerHTML=markup;
  show("detail",title);
}
function dismiss(){
  draft=null;field.target=null;field.draw();work="";
  sheet.close();
}
sheet.addEventListener("cancel",e=>{e.preventDefault();dismiss()});
sheet.addEventListener("click",e=>{if(e.target===sheet&&e.clientX<sheet.getBoundingClientRect().left)dismiss()});
function picture(type){
  const i=["marine","tank","viking","marauder"].findIndex(s=>String(type).toLowerCase().includes(s));
  return i>=0?drawings[i]:'<span class="otherUnit">'+ico(/scv|drone|probe/.test(type)?"factory":"unit")+'</span>';
}
function select(id,explicit){
  choice=id;
  refs=explicit||groups.find(g=>g.id===id)?.members.map(refOf)||[];
  cancelMode();
  updateRoster();
  if(live?.state)field.update(live.state,live.flow||{},refs);
}
function pick(id){
  if(owned.has(id))select("",[id]);
}
function updateRoster(){
  const takeover=human();
  $("groupCount").textContent=String(groups.length).padStart(2,"0");
  const list=groups.map((g,i)=>{
    const n=g.members.filter(u=>takeover.has(refOf(u))).length;
    return btn("team",'<span class="portrait">'+picture(g.members[0].type_ref)+'<small>'+String(i+1).padStart(2,"0")+'</small></span>'+
      '<span class="sqtext"><span class="sqtitle"><span>'+html(g.label)+'</span><b>'+g.members.length+'</b></span>'+
      '<span class="sqstate"><span>'+ico("layers")+html(g.kind)+'</span>'+(n?'<span class="tag user">接管 '+n+'</span>':"")+'</span></span>',
      'class="squad" data-i="'+i+'" aria-label="'+html(g.label+" "+g.members.length)+'" aria-pressed="'+(choice===g.id)+'"');
  }).join("");
  const placeholder='<div class="idleRoster">'+ico("layers")+'<strong>'+(session?"正在集结":"等待对局")+'</strong><span>'+(session?"当前没有可选单位":"开局后显示己方部队")+'</span></div>';
  const block=list||placeholder;
  if(rosterMarkup!==block){$("roster").innerHTML=block;rosterMarkup=block}
  $("take").innerHTML=ico("take")+"选择单位"+(refs.length?" · "+refs.length:"");
  $("take").disabled=!owned.size;
  $("readout").textContent=refs.length?"已选 "+refs.length+" 个单位":session?"己方 "+owned.size+" 个单位":"等待会话";
  for(const a of ["move","attack"])find('[data-act="'+a+'"]').disabled=!ready()||!refs.length||!field.real||sending;
}
function picker(){
  const picked=new Set(refs);
  details("选择单位",'<p>选择要直接指挥的单位，可跨编组多选。改变选区不会立即向游戏下令。</p><div class="actions">'+btn("all","全选")+btn("none","清空")+'</div><div id="units">'+
    [...owned].map(([id,u])=>'<label><input type="checkbox" value="'+html(id)+'" '+(picked.has(id)?"checked":"")+'>'+html(label(u.type_ref))+'<small>'+html(id)+'</small></label>').join("")+
    '</div><div class="actions">'+btn("use","使用选区",'class="primary"')+btn("protect","接管或归还",!$("directive-preview").hidden?"":"disabled")+"</div>");
}
function updateProduction(){
  $("nq").textContent=queue.length;
  $("queue").innerHTML=queue.map(item=>'<div class="buildrow"><span class="art">'+picture(item.type)+'</span><span class="buildcontent"><span>'+html(item.name)+'<small class="end">'+html(item.pct==null?"排队中":item.pct+"%")+'</small></span><small>'+html(item.where)+'</small></span></div>').join("")||'<div class="empty">暂无生产任务</div>';
}
function record(title,body,color="cyan",kind="feed",at=live?.state.game_time||0){
  log.unshift({title,body:String(body??""),at,color,kind});log.length=Math.min(log.length,120);
  if(kind==="orders"&&tab!=="orders")$("dot").hidden=false;
}
function once(key,...data){
  if(seen.has(key))return;
  seen.add(key);
  if(seen.size>500)seen.delete(seen.values().next().value);
  record(...data);
}
function feed(){
  for(const name of ["orders","feed"])find('[data-act="'+name+'"]').classList.toggle("chosen",tab===name);
  if(tab==="orders")$("dot").hidden=true;
  $("events").innerHTML=log.map((e,i)=>{
    if(tab==="orders"&&e.kind!=="orders")return "";
    return btn("event",'<span class="marker">'+ico(e.color==="red"?"alert":e.kind==="orders"?"terminal":"radar")+'</span><span class="recbody"><span class="rectop">'+html(e.title)+'<time>'+clock(e.at)+'</time></span><span class="recsub">'+html(e.body)+'</span></span>','class="record" data-i="'+i+'" style="--tone:var(--'+e.color+')"');
  }).join("")||'<div class="empty">暂无'+(tab==="orders"?"回执":"事件")+'</div>';
}
function events(s,f,health){
  for(const name of f.events?.frame||[])once("frame"+s.seq+name,"战场动态",name==="under_attack"?"遭遇攻击":formatEventName(name));
  for(const [ref,names] of Object.entries(f.events?.units||{}).slice(0,8)){
    once("unit"+s.seq+ref,label(owned.get(ref)?.type_ref)+" · "+ref,names.map(formatEventName).join(" / "),"amber");
  }
  for(const e of health?.apply_errors||[])once("err"+JSON.stringify(e),"游戏拒绝",e.reason||e.kind,"red","orders",e.game_time);
  const r=s.execution_receipts;
  if(r&&r.session_id===s.session_id){
    const labels={submitted:"已提交",rejected:"被拒绝",superseded:"指令已替换",order_observed:"观测到执行",native_echo:"游戏执行回显",order_already_present:"已有同一指令",tactical_state:"战术变化",orders_retained:"保持原指令",echo_unknown:"执行尚未确认",ownership_lost:"失去控制权",mission_progress:"任务进度",ownership_unknown:"控制权待核实",damage_observed:"观测到伤害",observed:"执行证据",damage:"伤害证据",enemy_damage_seen:"观测到敌方受损",unmatched_error:"未匹配的拒绝记录"};
    for(const e of r.recent||[]){
      const detail=[e.units?.length?e.units.length+" 个单位":"",e.phase,e.status,e.count?e.count+" 条":"",({move:"移动",attack:"攻击",train:"训练"})[e.kind]||e.kind,({player:"玩家",macro:"自动运营"})[e.source]||e.source,e.unit,e.reason==="user"?"手动下令":e.reason,e.submission?"关联 #"+e.submission:""].filter(Boolean).join(" · ");
      once("receipt"+r.epoch+"-"+e.id,labels[e.event]||e.event,detail||"指令记录 #"+e.id,e.event==="rejected"?"red":"cyan","orders",e.game_time);
    }
  }
  feed();
}
function strategy(f){
  const a=(f.strategies||[]).find(x=>x.status==="RUNNING")||f.strategies?.[0];
  $("goal").textContent=a?.instance_id|| (session?"等待战术":"等待对局");
  $("phase").textContent=a?.active_step|| (session?"对局中":"指挥中心");
  $("decision").textContent=a?.decision?formatBattleDecision(a.decision):a?"策略状态 · "+a.status:session?"暂无作战判断，可在战术规划中设置目标。":"连接对局后，这里将显示当前战术、执行阶段与决策依据。";
  $("tacticsGroup").textContent="应用编组 · "+(f.groups?.[0]?.group_id||"main_group");
}
function cancelMode(){
  field.action="";field.target=null;$("mapNotice").hidden=true;
  for(const b of all("#quick button[data-act]"))b.setAttribute("aria-pressed","false");
  field.draw();
}
function arm(mode){
  const before=field.action;cancelMode();
  if(before===mode||!ready()||!refs.length||!field.real)return;
  camera.tactical();field.action=mode;
  find('#quick [data-act="'+mode+'"]').setAttribute("aria-pressed","true");
  $("mapNotice").hidden=false;
  $("mapNotice").innerHTML=(mode==="attack"?"攻击":"移动")+" · 点击地图选择目标"+btn("cancel",ico("close"),'class="ib" aria-label="取消"');
}
function pointOrder(p){
  if(!field.valid(p))return notify("目标在可玩区域外，请重新点选");
  const action=field.action;
  if(!refs.length||!action||!ready())return;
  cancelMode();
  const target={x:+p.x.toFixed(2),y:+p.y.toFixed(2)};
  field.target=target;field.draw();
  preview("/api/command/direct",{unit_refs:[...refs],action,target},(action==="move"?"移动":"攻击")+" · "+refs.length+" 个单位 · ("+target.x+", "+target.y+")","直接命令会临时接管这些单位，空闲后按后端规则归还。");
}
function preview(path,body,title,hint){
  if(!ready()||sending)return notify("当前无法下令，请等待有效对局");
  draft={session,group:choice,revision:live.state.control_revision,path,body,title};
  details("核对指令",info(title)+"<p>"+html(hint)+"</p>"+
    '<div class="actions">'+btn("close","取消")+btn("confirm","确认发送",'class="primary"')+"</div>");
}
async function submit(){
  const d=draft;
  if(!d||sending)return;
  if(!ready()||!canSend(d,session,owned,live.state.control_revision,field)){
    dismiss();notify("会话、选区或控制权已变化，请重新核对");return;
  }
  brain.stop("已切换到手动指挥");dismiss();sending=true;controls();
  const key=crypto.randomUUID();
  try{
    const result=await fetchJSON(d.path,{method:"POST",headers:{"Content-Type":"application/json","X-SC2-Session":d.session,"X-SC2-Request":key},body:JSON.stringify(d.body)});
    if(d.session!==session)return;
    const macro=d.path==="/api/macro", direct=d.path==="/api/command/direct";
    const outcome=macro?describeMacroOutcome(result,d.body.enabled):null;
    const ok=outcome?outcome.level!=="error":direct?result.ok===true:result.ok!==false&&result.runtime?.ok!==false&&result.edit?.ok!==false;
    const msg=macro?outcome.text:direct&&ok?"已提交至本局，等待游戏回执":summarizeResult(result);
    if(d.body.message){appendChat(d.body.message,true);appendChat(result.reply||msg,false)}
    record(ok?"指令响应":"未被接受",d.title+" · "+msg,ok?"cyan":"red","orders");
    if(ok&&d.body.message===$("msg").value.trim())$("msg").value="";
    notify(msg);
    if(result.strategy){$("tactics-output").value=JSON.stringify(result.strategy,null,2);show("tactics","战术规划")}
  }catch(e){
    if(d.session===session){
      record("发送结果未确认",e.message+" · 请核对执行回执，避免重复下令","amber","orders");
      notify("未确认执行结果，请先查看回执");
    }
  }finally{sending=false;controls();feed();void poll()}
}
function controls(){
  const enabled=ready()&&!sending;
  for(const el of all('#say .send, #quick [data-act="macro"], #quick [data-act="reinforce"]'))el.disabled=!enabled;
  $("msg").disabled=!ready();
  find('#quick [data-act="macro"]').innerHTML=ico("factory")+"运营"+(session?(live.macro?.enabled?"开":"关"):"");
  updateRoster();
}
function bindSession(id){
  if(id===session)return;
  if(!id)startup=null;
  camera.session(id);brain.reset(id);
  session=id;lastSeq=null;lastMove=0;seen.clear();log=[];groups=[];refs=[];choice="";owned.clear();queue=[];live=null;
  field.reset();cancelMode();contextTime=0;contextRun++;
  $("msg").value="";$("dot").hidden=true;$("mapTitle").textContent=id?"战术地图":"地图预览";
  for(const i of ["plan-message","tactics-description","tactics-output","directive-input"])$(i).value="";
  if(sheet.open&&work!=="game")dismiss();
  if(id&&startup&&Date.now()-startup.at<120000)startup.session=id;
  if(id)record("对局已连接","已切换至当前会话","green","feed",0);
}
function disconnected(text,subtitle,clear=true){
  if(clear)bindSession("");
  if(!clear){stamp=-10000;brain.stop("状态已中断");camera.session("");cancelMode();if(draft)dismiss()}
  app.classList.remove("connected");
  $("connection").textContent=text;$("subfoot").textContent="指令已锁定";
  $("standby").hidden=false;find("#standby h2").textContent=text;
  find("#standby p").textContent=subtitle;
  if(clear){
    for(const i of ["ore","gas","supply","time"])$(i).textContent="—";
    strategy({});updateProduction();feed();
  }
  refreshDirectiveContext({session_id:"",running:false,units:[]});$("directiveOff").hidden=false;
  controls();
}
async function context(id){
  const generation=++contextRun;
  contextTime=Date.now();
  try{
    const data=await fetchJSON("/api/plan/context");
    if(generation!==contextRun||id!==session||activeSession()!==id)return;
    const maps=Object.values(data.maps||{}).flat();
    const list=$("plan-map-select"),prior=list.value;
    if(maps.length&&document.activeElement!==list){
      list.replaceChildren(...maps.map(m=>new Option(m.display_name||m.name,m.path)));
      if(maps.some(m=>m.path===prior))list.value=prior;
    }
    if(!id||!data.map_geometry||data.state?.session_id&&data.state.session_id!==id)return;
    if(!field.real&&field.setGeometry(data.map_geometry,true)){
      $("mapTitle").textContent=live?.state.map_name||data.map_geometry.map_name||(startup?.session===id&&startup.name)||data.map?.name||"战术地图";
      controls();
    }
  }catch{if(id&&!field.real)$("mapTitle").textContent="等待地图数据"}
}
function waiting(s,connected){
  const run=++serviceRun;
  const check=connectionState(s);
  const title=s?.result?"对局结束":check.kind==="offline"?check.label:"等待开局";
  const text=s?.error||s?.result||"在对局管理中选择地图，或等待本地服务载入战场。";
  disconnected(connected?title:"正在重连",connected?text:"读取状态超时，暂时无法下令。");
  if(s?.result||s?.error)return;
  fetchJSON("/api/game/status").then(status=>{
    if(run!==serviceRun||session||stopped)return;
    if(status.running)disconnected("载入战场","游戏正在启动，收到首帧后会自动显示战况。");
    else if(status.error)disconnected("未能开局",status.error);
  }).catch(()=>{if(run===serviceRun&&!session&&!stopped)disconnected("连接中断","自动重连中，暂时无法下令。")});
}
async function exitService(){
  if(!window.confirm("确认退出本地 Agent 服务？旧驾驶舱也会断开连接。"))return;
  try{
    const s=await fetchJSON("/api/game/status");
    if(s.running){$("gameResult").textContent="请先停止当前对局。";return}
    const r=await fetchJSON("/api/shutdown",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({confirm:true})});
    if(!r.ok)throw Error(r.error||"未确认退出");
    stopped=true;dismiss();disconnected("服务已退出","可关闭本页，使用启动器重新打开。");
    find("#standby button").hidden=true;
  }catch(e){$("gameResult").textContent=e.message}
}
async function poll(){
  if(fetching||stopped)return;
  fetching=true;
  try{
    const response=await fetchJSON("/api/live"),s=response.state,f=response.flow||{};
    if(stopped)return;
    if(!validState(s)){
      waiting(s,true);
      if(Date.now()-contextTime>10000)void context("");
      return;
    }
    serviceRun++;bindSession(s.session_id);
    if(lastSeq!==s.seq||s.seq==null){lastMove=performance.now();lastSeq=s.seq}
    if(performance.now()-lastMove>6500){disconnected("画面已停更","保留最后一帧，恢复前暂停下令。",false);return}
    live=response;stamp=performance.now();uiState.latestFlow=f;
    $("standby").hidden=true;app.classList.add("connected");
    $("connection").textContent="对局已连接";$("subfoot").textContent="帧 "+(s.seq??"—");
    const p=s.players[0];
    $("ore").textContent=p.minerals??"—";$("gas").textContent=p.vespene??"—";$("supply").textContent=(p.supply_used??"—")+" / "+(p.supply_cap??"—");$("time").textContent=clock(s.game_time);
    const next=sortGroups(s.units,f,uiState.typeNames);groups=next.roster;owned=next.owned;
    const selected=groups.find(g=>g.id===choice);
    const previous=refs;
    if(selected)refs=selected.members.map(refOf);
    else {refs=refs.filter(r=>owned.has(r));choice=""}
    if(field.action&&(previous.length!==refs.length||previous.some(r=>!refs.includes(r))))cancelMode();
    if(draft&&(!canSend(draft,session,owned,s.control_revision,field)||(draft.group&&draft.body.unit_refs&&draft.body.unit_refs.some(r=>!refs.includes(r))))){dismiss();notify("选区或控制权已变化，请重新核对")}
    field.update(s,f,refs);queue=production(s,uiState.typeNames);
    refreshDirectiveContext(s);$("directiveOff").hidden=!$("directive-preview").hidden;
    camera.session(session);brain.update(s);
    strategy(f);events(s,f,response.health);updateProduction();controls();
    if(!field.real&&Date.now()-contextTime>5000)void context(session);
  }catch(err){
    console.warn("Live update:",err.message);
    if(stopped)return;
    if(!session)waiting(null,false);
    else disconnected("连接中断","保留最后一帧，恢复前暂停下令。",false);
  }finally{fetching=false}
}
function action(name,i){
  switch(name){
    case "home":shell.classList.remove("expanded");field.home();cancelMode();break;
    case "exit":void exitService();break;
    case "game":show("game","对局管理");void refreshGameStatus();void context(session);break;
    case "advisor":show("advisor","AI 研判");break;
    case "plan":case "directive":case "tactics":show(name,"战术规划");break;
    case "close":dismiss();break;
    case "confirm":void submit();break;
    case "team":if(groups[i])select(groups[i].id);break;
    case "teams":case "take":if(owned.size)picker();else notify("暂无可选单位");break;
    case "all":case "none":all("#units input").forEach(n=>n.checked=name==="all");break;
    case "use":case "protect":{
      const ids=all("#units input:checked").map(b=>b.value);
      if(ids.some(r=>!owned.has(r)))return notify("选区有变化，请重新选择");
      if(name==="protect"&&!ids.length)return notify("请先选择要接管或归还的单位");
      select("",ids);
      if(name==="protect"){
        for(const opt of $("directive-units").options)opt.selected=ids.includes(opt.value);
        $("directive-units").dispatchEvent(new Event("change"));
        $("pickUnits").open=true;show("directive","战术规划");$("directive-input").focus();
      }else dismiss();
      break;
    }
    case "move":case "attack":arm(name);break;
    case "cancel":cancelMode();break;
    case "plus":case "minus":field.magnify(name==="plus"?1.25:.8);break;
    case "locate":field.home();break;
    case "layers":field.grid=!field.grid;$("grid").setAttribute("aria-pressed",String(field.grid));field.paint();break;
    case "expand":shell.classList.toggle("expanded");$("expand").innerHTML=ico(shell.classList.contains("expanded")?"shrink":"expand");break;
    case "macro":{
      const enabled=!live.macro?.enabled;
      preview("/api/macro",{enabled},(enabled?"开启":"关闭")+"自动运营","仅调整当前对局的经济与生产调度。");break;
    }
    case "reinforce":$("msg").value="补兵";$("msg").focus();break;
    case "samples":details("指令示例","<p>选一句放入输入框，核对后再发送。</p>"+["补兵","侦察","撤退","建造补给站"].map(s=>btn("example",s)).join(""));break;
    case "build":details("生产队列",info(queue.map(q=>q.where+" · "+q.name+" "+(q.pct==null?"":q.pct+"%")).join("\n")||"暂无生产任务")+"<p>可在指令栏输入补兵或具体生产要求。</p>");break;
    case "explain":details("本局指挥",info($("goal").textContent+" · "+$("phase").textContent+"\n"+$("decision").textContent)+
      (session?info($("directive-current").textContent+"\n"+$("directive-receipts").textContent):"")+'<div class="actions">'+btn("directive","查看分工")+btn("plan","任务规划")+"</div>");break;
    case "feed":case "orders":tab=name;feed();break;
    case "event":if(log[i])details(log[i].title,info(clock(log[i].at)+"\n"+log[i].body));break;
    case "log":details("本局记录",info(log.map(e=>clock(e.at)+"  "+e.title+" · "+e.body).join("\n")||"暂无记录"));break;
    case "help":details("指挥中心",info("1–9  选择编组　M  移动　A  攻击　Esc  取消\n滚轮缩放，按住地图拖动。选中己方单位或编组后，再选择动作与目标。")+
      "<p>原生视图中点击小地图移动镜头。移动和攻击会切回战术图。地图由地形和单位坐标绘制。待机底图为程序生成的示意地形，开局后使用本局数据。对局中断时自动锁定下令。</p><p>本局指挥确认会写入分工。直接下令后，请用执行回执和战场观测核实结果。指令和战术规划可能使用已配置的模型。</p>"+btn("game","对局管理"));break;
  }
}

$("quick").innerHTML=[["move","move","移动","M"],["attack","attack","攻击","A"],["directive","take","分工",""],["macro","factory","运营",""],["reinforce","plus","补兵",""]].map(([k,icon,text,key])=>btn(k,ico(icon)+text+(key?"<kbd>"+key+"</kbd>":""))).join("");
$("aiState").innerHTML="<b></b>".repeat(7);
$("grid").setAttribute("aria-pressed","true");
$("say").addEventListener("submit",e=>{
  e.preventDefault();const message=$("msg").value.trim();
  if(message)preview("/api/command",{message,quick:true},message,"将发送到当前对局。后端可能调用已配置的模型，或直接执行可识别的命令。");
});
app.addEventListener("click",e=>{
  const b=e.target.closest("button[data-act]");
  if(!b||b.disabled)return;
  if(b.dataset.act==="example"){dismiss();$("msg").value=b.textContent;$("msg").focus();return}
  action(b.dataset.act,+b.dataset.i);
});
document.addEventListener("keydown",e=>{
  if(sheet.open||e.isComposing||e.repeat||e.ctrlKey||e.altKey||e.metaKey||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName))return;
  const key=e.key.toLowerCase();
  if(key==="escape")cancelMode();
  else if(key==="m"||key==="a")arm(key==="a"?"attack":"move");
  else if(/^[1-9]$/.test(key))action("team",+key-1);
});

// The shared workbenches keep the backend's draft tokens and session checks.
initPlanning();initTactics();initDirectivePreview();
const camera=nativeView(ready,notify,cancelMode),brain=advisor(ready,record,notify);
window.addEventListener("sc2-plan-preview",()=>{if(ready())show("plan","战术规划")});
const writeButtons=new Set(["plan-apply","plan-rollback","mission-continue","tactics-apply","directive-confirm","directive-send","directive-check","plan-generate","tactics-generate","tactics-edit"]);
const prompts={"plan-map-stop":"停止当前对局？","plan-map-start":"启动所选对局？","tactics-apply":"确认将脚本应用到当前编组？","plan-rollback":"撤销所选方案？"};
sheet.addEventListener("click",e=>{
  const b=e.target.closest("button");if(!b)return;
  if((writeButtons.has(b.id)||/^(posture-|campaign-|memory-|review-)/.test(b.id))&&!ready()){e.stopImmediatePropagation();notify("请等待有效对局");return}
  if(prompts[b.id]&&!window.confirm(prompts[b.id])){e.stopImmediatePropagation();return}
  if(b.id==="plan-map-start"&&$("plan-map-select").value){
    startup={at:Date.now(),name:$("plan-map-select").selectedOptions[0]?.textContent};
    $("gameResult").textContent="正在请求开局…";
  }
},true);
new MutationObserver(()=>{if(work==="game")$("gameResult").textContent=$("plan-result").textContent}).observe($("plan-result"),{childList:true,subtree:true});
orb(0);disconnected("正在连接","正在读取本机对局。");void refreshTypeNames();void poll();
setInterval(poll,1000);
setInterval(()=>{if(sheet.open&&work==="game")void refreshGameStatus()},3500);

