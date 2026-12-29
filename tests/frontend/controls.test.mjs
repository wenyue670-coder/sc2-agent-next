// Exercise the shipped API and recording code without a game, microphone or network.
import { readFile } from "node:fs/promises";
import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";

const source = name => readFile(new URL("../../browser/static/" + name, import.meta.url), "utf8");
const load = code => import("data:text/javascript;base64," + Buffer.from(code).toString("base64"));
globalThis.window = new EventTarget();
if (!globalThis.crypto) globalThis.crypto = webcrypto;
const api = await load(await source("api.js"));
let finishOld;
globalThis.fetch = () => new Promise(resolve => { finishOld = resolve; });
const oldPoll = api.fetchJSON("/api/state");
const sent = [];
let game = "current";
globalThis.fetch = async (url, request) => {
  if (url === "/api/live") return Response.json({state: {session_id: game, running: true}});
  sent.push(request);
  return Response.json({ok: true, text: "暂停", reply: "已暂停"});
};
await api.fetchJSON("/api/live");
finishOld(Response.json({session_id:"previous", running:true}));
await assert.rejects(oldPoll, /旧快照/);
assert.equal(api.activeSession(), "current");
await api.fetchJSON("/api/command", {method:"POST", body:"{}"});
assert.equal(sent[0].headers.get("X-SC2-Session"), "current");
assert.ok(sent[0].headers.get("X-SC2-Request"));

globalThis.voiceTest = {...api, summarize: r => r.reply, appendChat: () => {}};
const voiceSource = (await source("voice.js")).replace(/^import .*;$/gm, "");
const { createVoiceController } = await load(
  "const {fetchJSON,activeSession,summarize,appendChat}=globalThis.voiceTest;\n" + voiceSource
);
let stopped = false;
const stream = {getTracks: () => [{stop: () => { stopped = true; }}]};
Object.defineProperty(globalThis, "navigator", {value:{mediaDevices:{getUserMedia:async () => stream}}, configurable:true});
globalThis.MediaRecorder = class {
  start() {}
  stop() {
    setImmediate(() => {
      this.ondataavailable({data:new Blob(["last packet"])});
      this.onstop();
    });
  }
};
const button = {classList:{toggle(){}},addEventListener(name,handler){this[name] = handler;}};
const result = {};
createVoiceController({button, input:{}, result, asrMode:{value:"cloud"}});
const next = () => new Promise(resolve => setImmediate(resolve));
async function capture(changeGame) {
  button.click();
  await next();
  if (changeGame) {
    game = "next";
    await api.fetchJSON("/api/live");
  }
  button.click();
  for(let i = 0; i < 20 && button.disabled; i++) await next();
  assert.equal(button.disabled, false);
}
await capture(false);
assert.equal(sent.length, 2);
assert.equal(atob(JSON.parse(sent[1].body).audio_base64), "last packet");
assert.notEqual(sent[1].headers.get("X-SC2-Request"), sent[0].headers.get("X-SC2-Request"));
assert.ok(stopped);
await capture(true);
assert.equal(sent.length, 2, "old recording must be discarded");
assert.match(result.textContent, /换局/);
console.log("control assertions passed");
