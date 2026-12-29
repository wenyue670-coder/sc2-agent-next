import {$} from "./art.js";
const TAU=2*Math.PI, clamp=(n,a,b)=>Math.max(a,Math.min(b,n)), frac=n=>n-Math.floor(n), rgen=s=>()=>((s=Math.imul(1664525,s)+1013904223>>>0)/4294967296);
const ctx2=(w,h)=>{const c=document.createElement("canvas");c.width=w;c.height=h;return c.getContext("2d")};
function stroke(c,points,color,w=1,fill=false){
 c.beginPath();points.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y));if(fill){c.closePath();c.fillStyle=color;c.fill()}else{c.strokeStyle=color;c.lineWidth=w;c.stroke()}
}
function circle(c,x,y,r,color,w=0,from=0,to=TAU){
 c.beginPath();c.arc(x,y,r,from,to);if(w){c.lineWidth=w;c.strokeStyle=color;c.stroke()}else{c.fillStyle=color;c.fill()}
}
function halo(c,x,y,r,col){const g=c.createRadialGradient(x,y,0,x,y,r);g.addColorStop(0,col);g.addColorStop(1,col.slice(0,7)+'00');circle(c,x,y,r,g)}
function box(c,x,y,w,h,color){c.fillStyle=color;c.fillRect(x,y,w,h)}

export function terrainArt(geo,{left,top,span}){
 const hs=geo.height_step||1,ps=geo.pathing_step||1;
 const mapUV=(x,y)=>[(x-left)*1000/span,(top-y)*1000/span];

 const n=896,c=ctx2(n,n),im=c.createImageData(n,n),pix=im.data,rand=rgen(29093);
 const elev=new Float32Array(n*n),path=new Float32Array(n*n),noise=Float32Array.from({length:65536},()=>rand()-.5);
 function mix(a,b,f){return a+(b-a)*f}
 function grain(x,y){
  let u=Math.floor(x),v=Math.floor(y),s=x-u,t=y-v,a=(u+v*256)&65535;
  return mix(mix(noise[a],noise[(a+1)&65535],s),mix(noise[(a+256)&65535],noise[(a+257)&65535],s),t)
 }
 function sample(field,x,y){
  if(!field?.length||!field[0]?.length)return 0;
  x=clamp(x,0,field[0].length-1);y=clamp(y,0,field.length-1);
  const u=Math.floor(x),v=Math.floor(y),s=x-u,t=y-v,a=field[v],b=field[v+1]||a;
  return mix(mix(a[u],a[u+1]??a[u],s),mix(b[u],b[u+1]??b[u],s),t)
 }
 // Render cliff edges and shadowing from the recorded elevations. Surface color and grain are illustrative.
 for(let j=0;j<n;j++)for(let i=0;i<n;i++){
  let k=i+n*j,x=(left+span*i/n)/hs+grain(i/13,j/12)*.23,y=(top-span*j/n)/hs+grain(j/17,i/16)*.24;
  let h=sample(geo.height,x,y),p=sample(geo.pathing,x*hs/ps,y*hs/ps);
  path[k]=clamp((p-.35)*3,0,1);
  elev[k]=clamp((h-165)*.46,0,11)+clamp((h-191)/16,0,2)*6+path[k]*1.7;
 }
 for(let j=0;j<n;j++)for(let i=0;i<n;i++){
  const k=i+n*j,z=elev[k],p=path[k],s=4*(1+n);
  const light=elev[Math.min(n*n-1,k+s)]-elev[Math.max(0,k-s)],shadow=Math.max(0,elev[Math.max(0,k-3*s)]-z);
  const dust=grain(i/36,j/36)*.55+grain(i/10,j/10)*.4+grain(i/3,j/3)*.3+(rand()-.5)*.33;
  const strata=grain(i/110,j/77)+grain(i/16,j/17)*.45;
  const edge=Math.abs(light),v=clamp(z/12,0,1),shelf=clamp((z-12)/14,0,1);
  const l=clamp((light*6.3-shadow*1.7)+edge*dust*9,-20,64)+dust*(10+v*17)+strata*10+5*p;
  const r=8+17*v+22*shelf,g=18+22*v+14*shelf,b=29+19*v+8*shelf;
  let tile=0;
  if(p>.92&&edge<.03){
   const a=(i+j)%64,d=(n+i-j)%64;
   tile=(a===0||d===0)?-4:(a===1||d===1)?3:0;
  }
  const tone=l*(.55+.45*v)+tile;
  pix[k*4]=r+tone*.94+Math.max(0,light*1.7);pix[k*4+1]=g+tone;pix[k*4+2]=b+tone*.98;pix[k*4+3]=255
 }
 c.putImageData(im,0,0);c.scale(n/1000,n/1000);
 for(let i=0;i<8800;i++){
  let x=rand()*1000,y=rand()*1000,k=Math.floor(y*n/1000)*n+Math.floor(x*n/1000);
  if(path[k]>.27||elev[k]<4)continue;
  let a=2+rand()*4;
  c.save();c.translate(x,y);c.rotate(rand()*6);
  stroke(c,[[-a,0],[-a/2,-a*.56],[a*.44,-a*.76],[a,0],[a*.1,a*.84]],"#0d1e29b5",1,true);
  stroke(c,[[-a,0],[-a/2,-a*.56],[a*.44,-a*.76],[0,0]],"#88a1a955",1,true);c.restore()
 }
 function crystal(x,y,r){
  stroke(c,[[x-r,y],[x-.3*r,y-1.55*r],[x+.87*r,y-.5*r],[x+r,y+r*.33],[x-r*.2,y+r]],"#094464",1,true);
  stroke(c,[[x-r,y],[x-.3*r,y-1.55*r],[x+.15*r,y+.24*r]],"#9bdeff",1,true);
  stroke(c,[[x+.15*r,y+.24*r],[x-.3*r,y-1.55*r],[x+.87*r,y-.5*r],[x+r,y+r*.33]],"#3cacf1",1,true)
 }
 for(const q of geo.mineral_fields||[]){
  let [x,y]=mapUV(q.x,q.y);
  halo(c,x,y,16,"#008bff72");crystal(x-3,y,3.7);crystal(x+2,y+1,3.5);crystal(x,y-2,3.7)
 }
 for(const q of geo.vespene_geysers||[]){
  let [x,y]=mapUV(q.x,q.y);
  halo(c,x,y,16,"#4ae68c7a");circle(c,x,y,6.6,"#152f30");circle(c,x,y,6.6,"#628e80",1.2);
  for(let k=0;k<3;k++){let a=k*TAU/3;circle(c,x+3*Math.sin(a),y+3*Math.cos(a),2,"#8eeeb0")}
 }
 return c.canvas
}

export function orb(t){
 let c=$("core").getContext("2d");c.clearRect(0,0,328,232);c.save();c.translate(164,116);halo(c,0,0,123,"#1ec9df47");
 let nodes=[];
 for(let i=0;i<112;i++){
 let y=1-i/55.5,ang=i*2.39996+t/5800,R=Math.sqrt(Math.max(0,1-y*y)),x=R*Math.cos(ang),z=R*Math.sin(ang);
 nodes.push([(x*.94-y*.34)*77,(x*.34+y*.94)*77,z])
 }
 for(let i=0;i<nodes.length;i++){
  const [x,y,z]=nodes[i];for(let j=0;j<i;j++){
  let p=nodes[j],d=(x-p[0])**2+(y-p[1])**2+((z-p[2])*77)**2;
  if(d<1830)stroke(c,[[x,y],[p[0],p[1]]],"rgba(66,224,249,"+(.29+z*.23)+")",1.1)
  }
  circle(c,x,y,1.7+z*1.1,"rgba(129,249,255,"+(.58+.4*z)+")")
 }
 for(let i=0;i<6;i++)circle(c,0,0,90+(i%2)*6,"#6aeafa66",1.2,i*1.04+t*.0001,i*1.04+.6+t*.0001);c.restore()
}

// An abstract landscape for the disconnected screen. Never use it for orders.
export function idleTerrain() {
  const size = 72;
  const height = [], pathing = [];
  for (let j = 0; j <= size; j++) {
    const heights = [], paths = [];
    for (let i = 0; i <= size; i++) {
      const x = i - size / 2, y = j - size / 2;
      const ridge = Math.abs(y - x * 0.62 + 5 * Math.sin(x / 6));
      const island = Math.hypot(x, y * 1.3) + 2 * Math.cos(y / 3) + Math.sin(x / 2);
      const shelf = island > 32 ? 156 : ridge < 5 ? 174 : ridge < 14 ? 189 : 211;
      const crossing = Math.abs(y + x * 0.8) < 4;
      heights.push(crossing && island < 28 ? 189 : shelf);
      paths.push(island < 32 && (ridge > 5 || crossing) ? 1 : 0);
    }
    height.push(heights);
    pathing.push(paths);
  }
  return {height, pathing, height_step: 2.5, pathing_step: 2.5, map_size: {width: 180, height: 180}};
}
