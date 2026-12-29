// All durations are in game seconds. Tickets and their expiry remain server-owned.
export const minGap=45;
const settle=3;
const openingLead=18;
const available=(c,s)=>!!c.available&&!c.arsenal?.danger&&!s.forecast?.inbound;
const room=(until,t,lead)=>until==null||until-t>lead;
const atRisk=(c,lead)=>{
  // A sighting expires after 75 game seconds. Don't sample just as the
  // current counter is likely to disappear.
  const age=c.sightings?.[c.counter]?.age;
  return age!=null&&age+lead>=75;
};

export function decisionClock(){
  let lead=openingLead,signature="",since=0,last=-Infinity,attemptedWave,attemptedSetback;
  function observe(s){
    const c=s.campaign||{},b=s.command_board||{},t=s.game_time;
    const key=JSON.stringify([s.session_id,s.control_revision,c.identity,c.generation,
      available(c,s),c.counter,c.arsenal?.detection,b.safe,b.phase,b.wave]);
    if(key!==signature||t<last||t-last>6){signature=key;since=t}
    last=t;
  }
  function predict(seconds){
    if(Number.isFinite(seconds)&&seconds>0)lead=Math.max(10,Math.min(34,Math.ceil(.4*lead+.6*(seconds+4))));
  }
  function pick(s){
    const c=s.campaign||{},b=s.command_board||{},t=s.game_time;
    const wait=reason=>({reason});
    if(!Number.isFinite(t)||t!==last||s.running===false||s.result)return wait("等待实时战况");
    if(s.forecast?.inbound||c.arsenal?.danger)return wait("基地未安全，暂缓研判");
    if(t-since<settle)return wait("等待战况稳定");
    if(b.active)return wait("当前调度仍在执行");
    if(c.remaining!=null&&c.remaining<=lead)return wait("剩余时间不足");
    const r=c.recovery;
    const choose=(mode,reason,key)=>({mode,reason,key,lead});
    if(available(c,s)&&!atRisk(c,lead)&&room(c.plan?.until,t,lead)){
      if(r?.open&&r.id!=null&&r.id!==attemptedSetback&&r.age+lead<70&&
         r.choices?.length>1&&b.safe!==false&&b.front<b.required){
        return choose("recovery","受损部队仍在重整",r.id);
      }
      if(!c.contingency&&!c.arsenal?.fixed){
        return choose("arms",c.species?.length?"按近期敌情准备下一波":"生产基地就绪，提前规划混编");
      }
      if(!c.plan&&!c.researching&&c.workers>=18&&c.bars>=1&&
          (!c.attack||!c.armor||c.expandable&&!c.second)){
        return choose("economy","有安全生产基地，提前安排投资");
      }
    }
    // A posture edit increments control_revision and would invalidate a
    // standing contingency or recovery. Don't displace either automatically.
    if(c.contingency||r?.active||r?.open)return wait("现有预案继续执行");
    if(!b.safe||!s.battlefield?.army||b.threat>0||!Object.keys(b.choices||{}).length)
      return wait("等待安全的调度机会");
    const wave=JSON.stringify([b.started,b.wave,b.phase==="attack"]);
    if(wave===attemptedWave)return wait("本波已研判");
    if(b.phase==="attack"&&b.wave!=null&&t-b.wave+lead<30&&!b.visible&&b.front>=10)
      return choose("posture","主力刚出发，提前安排增援",wave);
    const reserve=Math.max(3,Math.ceil((c.bars||1)*lead/16));
    if(["retreat","regroup"].includes(b.phase)&&b.required-b.front>=reserve&&b.losses>0)
      return choose("posture","上波受损，集结尚有余量",wave);
    return wait("临近接敌或转阶段，保留本地调度");
  }
  function sent(candidate){
    if(candidate.mode==="posture")attemptedWave=candidate.key;
    if(candidate.mode==="recovery")attemptedSetback=candidate.key;
  }
  return {observe,pick,predict,sent};
}

export function appliedOrder(mode,result){
  return {arms:result.contingency,economy:result.plan,recovery:result.response,posture:result.order}[mode];
}

// Acceptance alone is not proof. Read back the same id from a later live snapshot.
export function inForce(mode,order,s){
  if(!order?.id||s.running===false||s.result||s.game_time<order.since||s.game_time>=order.until)return false;
  const c=s.campaign||{},a=c.arsenal;
  if(mode==="arms")return c.available&&c.contingency?.id===order.id&&c.contingency.source==="model"&&
    a?.active&&a.plan_id===order.id&&!a.guard&&a.route===order.route&&a.selected===order.mode;
  if(mode==="economy")return c.available&&c.plan?.id===order.id&&c.plan.route===order.route&&
    c.plan.economy===order.economy&&!!c.progress;
  if(mode==="recovery")return c.available&&c.recovery?.active?.id===order.id&&c.recovery.active.mode===order.mode;
  const current=s.command_board?.active;
  return mode==="posture"&&current?.id===order.id&&current.choice===order.choice&&!!current.effect;
}
