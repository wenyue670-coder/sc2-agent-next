// Browser-level cockpit check: does the page actually render, with live data, without
// throwing? The pure-logic tests assert helpers in isolation and `node --check` catches
// syntax; neither proves the cockpit renders. 005 shipped a white screen behind a green
// gate once, which is what this closes.
//
// Requires a CDP browser already running:
//   msedge --headless=new --disable-gpu --remote-debugging-port=9223 --user-data-dir=%TEMP%\edge_cdp about:blank
//
// Usage:
//   node tools/cockpit_check.js [url] [cdpPort] [seconds]
// Exits non-zero on any console error or uncaught exception.

const url = process.argv[2] || "http://127.0.0.1:8000/";
const cdpPort = process.argv[3] || "9223";
const seconds = Number(process.argv[4] || 12);

async function main() {
  const page = await (
    await fetch(`http://127.0.0.1:${cdpPort}/json/new?${encodeURIComponent(url)}`, { method: "PUT" })
  ).json();
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = reject;
  });

  let nextId = 0;
  const pending = new Map();
  const consoleErrors = [];
  const exceptions = [];
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg);
      pending.delete(msg.id);
      return;
    }
    if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
      consoleErrors.push(msg.params.args.map((a) => a.value || a.description || "").join(" "));
    }
    if (msg.method === "Runtime.exceptionThrown") {
      exceptions.push(msg.params.exceptionDetails.text);
    }
  };
  const send = (method, params = {}) =>
    new Promise((resolve) => {
      const id = ++nextId;
      pending.set(id, resolve);
      ws.send(JSON.stringify({ id, method, params }));
    });

  await send("Runtime.enable");
  await send("Page.enable");
  console.log(`watching ${url} for ${seconds}s...`);
  await new Promise((r) => setTimeout(r, seconds * 1000));

  const probe = `(() => {
    const q = (s) => document.querySelector(s);
    const txt = (s) => { const e = q(s); return e ? (e.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 200) : "(missing)"; };
    const canvas = q("#map-canvas") || document.querySelector("canvas");
    let drawn = false;
    if (canvas) {
      const d = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
      for (let i = 3; i < d.length; i += 4000) { if (d[i] !== 0) { drawn = true; break; } }
    }
    return JSON.stringify({
      title: document.title,
      canvasDrawn: drawn,
      layerToggles: document.querySelectorAll('[id^="layer-"]').length,
      flowGraphNodes: document.querySelectorAll(".flow-node").length,
      flowEdges: document.querySelectorAll(".flow-edge").length,
      activeNode: document.querySelectorAll(".flow-node.active").length,
      flow: txt("#flow-strategies"),
      lanes: txt("#production-lanes"),
      body: (document.body.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 260),
    }, null, 1);
  })()`;
  const res = await send("Runtime.evaluate", { expression: probe, returnByValue: true });
  console.log(res.result.result.value);
  console.log(`consoleErrors=${consoleErrors.length} exceptions=${exceptions.length}`);
  consoleErrors.slice(0, 5).forEach((e) => console.log("  ERR " + e));
  exceptions.slice(0, 5).forEach((e) => console.log("  EXC " + e));
  ws.close();
  if (consoleErrors.length || exceptions.length) process.exitCode = 1;
}

main().catch((e) => {
  console.error("cockpit check failed: " + e.message);
  process.exitCode = 2;
});
