import assert from "node:assert/strict";
import {decisionClock,inForce,minGap} from "../../browser/static/command/decision-time.js";
const clock=decisionClock();
const s={session_id:"u",running:true,game_time:0,control_revision:1,forecast:{},battlefield:{army:0},
 campaign:{available:false,counter:"UNKNOWN",workers:18,bars:1,arsenal:{}},
 command_board:{phase:"regroup",safe:true,choices:{MASS:"a"},required:8,front:0,losses:0}};
const c=s.campaign,b=s.command_board;
function next(dt=2){s.game_time+=dt;clock.observe(s);return clock.pick(s)}
function stable(){next();next();return next()}
assert.equal(minGap,45);
assert.equal(stable().mode,undefined);
c.available=true;
assert.equal(next().mode,undefined);
assert.equal(stable().mode,"arms");
c.contingency={id:"first",source:"model",route:"B",mode:"L",until:300,since:8};
c.arsenal={plan_id:"first",route:"B",active:true,selected:"L",guard:"safety"};
assert.equal(inForce("arms",c.contingency,s),false);
c.arsenal.guard=null;
assert.ok(inForce("arms",c.contingency,s));
assert.ok(!inForce("arms",{...c.contingency,id:"other"},s));
assert.equal(stable().mode,"economy");
const plan=c.plan={id:"econ",route:"WEAPONS",economy:"HOLD",since:10,until:270};
assert.equal(inForce("economy",plan,s),false);
c.progress="工程站准备";
assert.ok(inForce("economy",plan,s));
s.battlefield.army=10;b.losses=1;
assert.equal(stable().mode,undefined);
c.recovery={id:"setback",age:57,open:true,choices:["R","M"]};
assert.equal(stable().mode,undefined);
c.recovery.age=4;
const recovery=stable();
assert.equal(recovery.mode,"recovery");clock.sent(recovery);
assert.equal(stable().mode,undefined);
c.recovery=null;c.contingency=null;c.available=false;
b.front=7;assert.equal(stable().mode,undefined);
b.front=3;assert.equal(stable().mode,"posture");
s.forecast.inbound=1;assert.equal(stable().mode,undefined);
s.forecast.inbound=0;c.available=true;c.counter="HEAVY";c.sightings={HEAVY:{age:70}};
b.front=8;
assert.equal(stable().mode,undefined);
c.sightings.HEAVY.age=3;
assert.equal(next().mode,"arms");
b.safe=false;c.arsenal.danger=true;
assert.equal(next().mode,undefined);
c.arsenal.danger=false;b.safe=true;
assert.equal(next().mode,undefined);
s.control_revision++;
assert.equal(next().mode,undefined);
assert.equal(stable().mode,"arms");
s.running=false;
assert.equal(stable().mode,undefined);
// A preview, a mismatched receipt, or a queued posture is not a live effect.
s.running=true;
const order={id:"x",mode:"P",choice:"COLUMN",since:1,until:400};
c.recovery={active:order};
assert.ok(inForce("recovery",order,s));
assert.ok(!inForce("recovery",{...order,mode:"M"},s));
c.available=false;
assert.ok(!inForce("recovery",order,s));
b.active=order;
assert.ok(!inForce("posture",order,s));
order.effect={at:s.game_time};
assert.ok(inForce("posture",order,s));
assert.ok(!inForce("posture",order,{...s,game_time:order.until}));
// A slow response narrows the next window. Still sample a fresh wave when it is safe.
const fresh=decisionClock();
c.recovery=null;c.plan=null;c.arsenal.danger=false;c.sightings={};
Object.assign(b,{wave:s.game_time,active:null,phase:"attack",front:12,choices:{COLUMN:"b"}});
function advance(dt){s.game_time+=dt;fresh.observe(s);return fresh.pick(s)}
advance(0);advance(2);
assert.equal(advance(2).mode,"posture");
fresh.predict(29);
assert.equal(advance(2).mode,undefined);
b.wave=s.game_time;advance(0);advance(2);
assert.equal(advance(2).mode,undefined);
fresh.predict(8);b.wave=s.game_time;advance(0);advance(2);
assert.equal(advance(2).mode,"posture");
console.log("assertions passed for timing, revision, near-deadline decisions, in-force checks and conflicts");
