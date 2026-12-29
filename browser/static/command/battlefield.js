import { $,find } from "./art.js";
import { idleTerrain, terrainArt } from "./terrain.js";

const clamp=(x,min,max)=>Math.max(min,Math.min(max,x));
const xy=p=>p && Number.isFinite(p.x) && Number.isFinite(p.y);
const areaOf=g=>g?.playable_area?.tl && g?.playable_area?.br ? [g.playable_area.tl.x,g.playable_area.tl.y,g.playable_area.br.x,g.playable_area.br.y] : [0,0,g?.map_size?.width,g?.map_size?.height];

export class Battlefield {
  constructor(pick, order) {
    this.pick=pick;
    this.order=order;
    this.el=$("terrain");
    this.grid=true;
    this.zoom=1;
    this.cx=this.cy=.5;
    this.drag=null;
    this.rows=[];
    this.selected=new Set();
    this.example=idleTerrain();
    this.reset();
    const point=e=>{
      const r=this.el.getBoundingClientRect();
      return [e.clientX-r.left,e.clientY-r.top];
    };
    this.el.addEventListener("wheel",e=>{
      if(e.ctrlKey||e.metaKey)return;
      e.preventDefault();
      this.magnify(e.deltaY<0?1.25:.8,...point(e));
    },{passive:false});
    this.el.addEventListener("pointerdown",e=>{
      if(e.button!==0||e.target!==this.el||this.drag)return;
      const [x,y]=point(e);
      this.drag={x,y,id:e.pointerId,cx:this.cx,cy:this.cy};
      this.el.setPointerCapture(e.pointerId);
    });
    this.el.addEventListener("pointermove",e=>{
      const [x,y]=point(e), d=this.drag;
      if(d?.id===e.pointerId && (d.moved||Math.hypot(x-d.x,y-d.y)>5)){
        d.moved=true;
        this.cx=d.cx+(d.x-x)/this.side;
        this.cy=d.cy+(d.y-y)/this.side;
        this.paint();
      }
      const p=this.world(x,y);
      if(this.valid(p))$("readout").textContent="X "+p.x.toFixed(1)+"   Y "+p.y.toFixed(1)+"   ·   "+Math.round(this.zoom*100)+"%";
    });
    this.el.addEventListener("pointerup",e=>{
      const d=this.drag;
      if(!d||d.id!==e.pointerId)return;
      this.drag=null;
      if(d.moved||!this.online)return;
      const [x,y]=point(e), p=this.world(x,y);
      if(this.action){this.order(p);return}
      let hit=null,best=16;
      for(const u of this.rows){
        const [a,b]=this.screen(u.pos),dist=Math.hypot(a-x,b-y);
        if(u.owner===0&&dist<best){hit=u;best=dist}
      }
      if(hit)this.pick(hit.unit_ref);
    });
    this.el.addEventListener("lostpointercapture",()=>{this.drag=null});
    new ResizeObserver(()=>this.resize()).observe(this.el);
    this.resize();
  }
  reset() {
    this.online=false;
    this.real=false;
    this.rows=[];this.flow={};this.structures=[];this.selected.clear();
    this.action="";this.target=null;this.drag=null;
    this.setGeometry(this.example,false);
  }
  setGeometry(g,real) {
    const area=areaOf(g);
    if(real&&(!area.every(Number.isFinite)||area[2]<=area[0]||area[3]<=area[1]))return false;
    this.real=real;
    this.bounds=g?area:[0,0,180,180];
    const [x,y,r,t]=this.bounds;
    this.span=Math.max(r-x,t-y)*1.08;
    this.left=(x+r-this.span)/2;
    this.top=(t+y+this.span)/2;
    this.art=null;
    if(g?.height?.length){
      try{this.art=terrainArt(g,this)}catch{this.art=null}
    }
    this.home();
    return true;
  }
  home(){this.cx=this.cy=.5;this.zoom=1;this.paint()}
  valid(p){
    const [x,y,r,t]=this.bounds;
    return this.real&&xy(p)&&p.x>=x&&p.x<=r&&p.y>=y&&p.y<=t;
  }
  screen(p){return [this.ox+(p.x-this.left)*this.scale,this.oy+(this.top-p.y)*this.scale]}
  world(x,y){return {x:this.left+(x-this.ox)/this.scale,y:this.top-(y-this.oy)/this.scale}}
  magnify(k,x=this.w/2,y=this.h/2){
    const z=this.zoom;
    this.zoom=clamp(z*k,1,5);
    this.cx+=(x-this.w/2)*(1-z/this.zoom)/this.side;
    this.cy+=(y-this.h/2)*(1-z/this.zoom)/this.side;
    this.paint();
  }
  resize(){
    this.w=this.el.clientWidth;this.h=this.el.clientHeight;
    const d=Math.min(window.devicePixelRatio||1,2);
    for(const id of ["ground","tactical"]){
      const canvas=$(id);
      canvas.width=Math.max(1,Math.round(this.w*d));canvas.height=Math.max(1,Math.round(this.h*d));
      canvas.getContext("2d").setTransform(d,0,0,d,0,0);
    }
    this.paint();
  }
  paint(){
    if(!this.w||!this.h)return;
    const w=this.w,h=this.h;
    this.side=Math.min(w,h)*this.zoom;
    const bx=Math.min(.5,w/this.side/2),by=Math.min(.5,h/this.side/2);
    this.cx=clamp(this.cx,bx,1-bx);this.cy=clamp(this.cy,by,1-by);
    this.ox=w/2-this.side*this.cx;this.oy=h/2-this.side*this.cy;
    this.scale=this.side/this.span;
    const c=$("ground").getContext("2d");
    c.fillStyle="#08131d";c.fillRect(0,0,w,h);
    if(this.art){
      c.globalAlpha=this.real?1:.56;
      c.drawImage(this.art,this.ox,this.oy,this.side,this.side);
      c.globalAlpha=1;
    }
    if(this.grid){
      const gap=this.scale*10;
      c.lineWidth=1;c.strokeStyle="#a0e4fc13";c.beginPath();
      const [ax,ay]=this.screen({x:0,y:0});
      for(let x=ax%gap;x<w;x+=gap){c.moveTo(x,0);c.lineTo(x,h)}
      for(let y=ay%gap;y<h;y+=gap){c.moveTo(0,y);c.lineTo(w,y)}
      c.stroke();
    }
    this.draw();
  }
  update(state,flow,refs){
    if(!this.online&&this.art)this.setGeometry(null,false);
    this.online=true;
    this.rows=(state.units||[]).filter(u=>xy(u.pos)&&u.owner>=0&&!String(u.type_ref).startsWith("neutral/"));
    this.structures=(state.buildings||[]).filter(b=>b.owner>=0&&!String(b.type_ref).startsWith("neutral/"));
    this.flow=flow;
    this.selected=new Set(refs);
    if(!this.real&&this.rows.length){
      const max=Math.max(180,...this.rows.map(u=>Math.max(u.pos.x,u.pos.y)+6));
      if(max>this.span){this.top=this.span=max;this.left=0;this.paint()}
    }
    this.draw();
  }
  draw(){
    if(!this.w)return;
    const c=$("tactical").getContext("2d");
    c.clearRect(0,0,this.w,this.h);
    if(!this.online)return;
    function ring(x,y,r,color){
      c.beginPath();c.arc(x,y,r,0,Math.PI*2);c.lineWidth=1.5;c.strokeStyle=color;c.stroke()
    }
    for(const b of this.structures){
      const p=b.placement;
      if(xy(p?.tl)&&xy(p?.br)){
        const [x,y]=this.screen(p.tl),[u,v]=this.screen({x:p.br.x+1,y:p.br.y+1});
        c.strokeStyle=b.owner===0?"#6cddff":"#ff7586";c.fillStyle=c.strokeStyle+"35";
        c.fillRect(x,y,u-x,v-y);c.strokeRect(x,y,u-x,v-y);
      }else if(xy(b.pos)){
        const [x,y]=this.screen(b.pos);c.fillStyle=b.owner===0?"#6cddff":"#ff7586";c.fillRect(x-5,y-5,10,10);
      }
    }
    for(const s of this.flow.strategies||[])for(const a of s.last_actions||[]){
      if(!xy(a.params?.target))continue;
      const [x,y]=this.screen(a.params.target);
      ring(x,y,10,"#ffc16a9c");
    }
    for(const u of this.rows){
      const [x,y]=this.screen(u.pos),ours=u.owner===0, selected=ours&&this.selected.has(u.unit_ref);
      const r=clamp(this.scale*.7,3.4,7);
      if(selected)ring(x,y,r+3,"#ffd276");
      c.save();c.translate(x,y);c.fillStyle=ours?"#68e6ff":"#ff6677";
      c.strokeStyle="#091420";c.lineWidth=1.2;c.beginPath();
      if(ours)c.arc(0,0,r,0,Math.PI*2);
      else {c.rotate(Math.PI/4);c.rect(-r,-r,2*r,2*r)}
      c.fill();c.stroke();c.restore();
    }
    if(this.target){
      const [x,y]=this.screen(this.target);ring(x,y,11,"#ffcc68");ring(x,y,4,"#ffcc68");
    }
    const chosen=this.rows.filter(u=>u.owner===0&&this.selected.has(u.unit_ref));
    if(!chosen.length)return;
    const [x,y]=this.screen({x:chosen.reduce((n,u)=>n+u.pos.x,0)/chosen.length,y:chosen.reduce((n,u)=>n+u.pos.y,0)/chosen.length});
    if(x<0||x>this.w||y<0||y>this.h)return;
    c.font='600 12px "Microsoft YaHei",sans-serif';c.textAlign="center";
    const name="已选  "+chosen.length, t=y<85?y+32:y-27;
    c.fillStyle="#081b28ef";c.fillRect(x-36,t-16,72,24);c.fillStyle="#ffd37e";c.fillText(name,x,t);
  }
}
