import {formatTypeRef} from "../format.js";

export const html=value=>String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
export const clock=value=>{
  const t=Math.floor(Math.max(0,Number(value)||0));
  return String(Math.floor(t/60)).padStart(2,"0")+":"+String(t%60).padStart(2,"0");
};
export const refOf=u=>u.unit_ref;
export function validState(s){
  return Boolean(s?.session_id && s.running!==false && !s.result && !s.error &&
    !["fake","error"].includes(s.source) && Array.isArray(s.units) && s.players?.["0"]);
}

const common={marine:"陆战队员",marauder:"掠夺者",siege_tank:"攻城坦克",scv:"工程车",viking:"维京战机",barracks:"兵营",command_center:"指挥中心",supply_depot:"补给站",factory:"重工厂",medivac:"医疗运输机"};
export function unitName(type,names){
  const title=formatTypeRef(type,names);
  if(title&&title!==type)return title;
  const short=String(type||"").split("/").pop();
  return common[short]||short||"单位";
}

export function sortGroups(units,flow,names){
  const owned=new Map(units.filter(u=>u.owner===0&&typeof u.unit_ref==="string"&&u.unit_ref).map(u=>[refOf(u),u]));
  const roster=[],byType=new Map(),leased=new Set();
  for(const group of flow.groups||[]){
    const members=[...new Set(group.leased_units||[])].map(id=>owned.get(id)).filter(Boolean);
    if(!members.length)continue;
    for(const m of members)leased.add(refOf(m));
    roster.push({id:"g:"+group.group_id,label:group.group_id,kind:"兵权组",members});
  }
  for(const u of owned.values()){
    if(leased.has(refOf(u)))continue;
    if(!byType.has(u.type_ref))byType.set(u.type_ref,[]);
    byType.get(u.type_ref).push(u);
  }
  for(const [type,members] of byType)roster.push({id:"t:"+type,label:unitName(type,names),kind:"按兵种",members});
  return {roster,owned};
}

export function production(state,names){
  const list=[];
  for(const b of state.buildings||[]){
    if(b.owner!==0)continue;
    const where=unitName(b.type_ref,names);
    if(Number.isFinite(b.progress)&&b.progress<1){
      list.push({name:where,where:"建造中",pct:Math.round(100*b.progress),type:b.type_ref});
    }
    for(const q of b.production?.queue||[]){
      const type=typeof q==="string"?q:q?.type_ref||q?.ability;
      list.push({name:unitName(type,names),where,type,pct:Number.isFinite(q?.progress)?Math.round(q.progress*100):null});
    }
  }
  return list;
}

export function canSend(order,session,owned,revision,geometry){
  if(!order||!session||order.session!==session||order.revision!==revision)return false;
  if(order.path!=="/api/command/direct")return true;
  return geometry.valid(order.body.target) && order.body.unit_refs.length>0 &&
    order.body.unit_refs.every(ref=>owned.has(ref));
}
