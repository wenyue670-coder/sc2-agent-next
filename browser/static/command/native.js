import { fetchJSON } from "../api.js";
import { $ } from "./art.js";

// The tactical map and native camera are in different coordinate systems.
function paint(canvas,w,h,src) {
  if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h}
  const ctx=canvas.getContext("2d",{alpha:false});
  const frame=ctx.createImageData(w,h),dst=frame.data;
  for(let i=0,j=0;i<src.length;i+=3,j+=4){
    dst[j]=src[i];dst[j+1]=src[i+1];dst[j+2]=src[i+2];dst[j+3]=255;
  }
  ctx.putImageData(frame,0,0);
}
export function nativeView(ready,notify,cancel) {
  const terrain=$("terrain"),button=$("cameraSwitch"),mini=$("nativeMini"),screen=$("nativeScene");
  let id="",last=0,seen=0,want=true,controller,timer,epoch=0;
  function render(on) {
    terrain.classList.toggle("native",on);
    $("nativeView").hidden=!on;
    button.textContent=on?"战术图":"原生";
    button.setAttribute("aria-pressed",String(on));
    button.disabled=!id;
  }
  function tactical(){
    want=false;
    controller?.abort();
    clearTimeout(timer);
    render(false);
  }
  function session(next) {
    if(id===next)return;
    tactical();
    epoch++; id=next; last=seen=0;want=true;
    screen.width=mini.width=1;
    button.title="切换游戏镜头";
    render(false);
    if(id)timer=setTimeout(()=>poll(epoch),0);
  }
  async function poll(version){
    if(!id||version!==epoch||!want)return;
    const request=controller=new AbortController();
    const abort=setTimeout(()=>request.abort(),2200);
    let delay=160;
    try {
      if(document.hidden||!ready()){delay=900;return}
      const r=await fetch("/api/native/frame?since="+last,{cache:"no-store",headers:{"X-SC2-Session":id},signal:request.signal});
      if(r.status===404||r.status===405){
        if(version===epoch&&controller===request){
          tactical();button.title="当前服务没有原生画面，请使用新版启动器";
        }
        return;
      }
      if(r.status===204){if(!seen)delay=700;return}
      if(!r.ok)throw Error();
      const data=await r.arrayBuffer();
      if(version!==epoch||controller!==request||!ready()||!want||request.signal.aborted)return;
      const view=new DataView(data);
      const [seq,loop,w,h,mw,mh]=Array.from({length:6},(_,i)=>view.getUint32(i*4,true));
      const n=w*h*3;
      if(!seq||!w||!h||!mw||!mh||w>960||h>540||mw>320||mh>320||data.byteLength!==24+n+mw*mh*3)throw Error();
      const rgb=new Uint8Array(data,24,n);
      if(!rgb.some(x=>x!==rgb[0]))throw Error();
      paint(screen,w,h,rgb);paint(mini,mw,mh,new Uint8Array(data,24+n));
      last=seq;seen=performance.now();
      $("nativeLoop").textContent="游戏镜头 · "+loop;
      render(true);
    } catch {delay=1100}
    finally {
      clearTimeout(abort);
      if(version===epoch&&controller===request&&want){
        if(seen&&performance.now()-seen>3000){render(false);seen=0;notify("原生画面中断，已恢复战术地图")}
        timer=setTimeout(()=>poll(version),delay);
      }
    }
  }
  button.addEventListener("click",()=>{
    if(terrain.classList.contains("native"))return tactical();
    if(button.title.includes("启动器"))return notify(button.title);
    if(!ready())return;
    cancel();
    controller?.abort();clearTimeout(timer);
    want=true;last=0;
    notify("正在请求本局镜头，暂时保留战术图");
    void poll(++epoch);
  });
  mini.addEventListener("click",async e=>{
    if(!ready()||!want||performance.now()-seen>3000)return;
    const box=mini.getBoundingClientRect();
    const x=Math.floor((e.clientX-box.left)*mini.width/box.width),y=Math.floor((e.clientY-box.top)*mini.height/box.height);
    const sid=id;
    try {
      const r=await fetchJSON("/api/native/camera",{method:"POST",headers:{"Content-Type":"application/json","X-SC2-Session":sid},body:JSON.stringify({x,y})});
      if(!r.ok)throw Error();
    }catch{if(sid===id)notify("镜头未能移动，请稍后重试")}
  });
  render(false);
  return {session,tactical};
}
