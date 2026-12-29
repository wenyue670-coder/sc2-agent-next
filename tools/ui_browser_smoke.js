// Minimal headless Edge/Chrome CDP smoke: open cockpit, submit a chat message,
// and read back the rendered chat result. No external npm dependencies.
//
// Usage:
//   node tools/ui_browser_smoke.js [url] [cdpPort]
//
// The CDP browser must already be running, e.g.:
//   msedge --headless=new --remote-debugging-port=9223 --user-data-dir=%TEMP%\edge_cdp about:blank

const url = process.argv[2] || "http://127.0.0.1:8765/";
const cdpPort = process.argv[3] || "9223";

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
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg);
      pending.delete(msg.id);
    }
  };

  const send = (method, params = {}) =>
    new Promise((resolve) => {
      const id = ++nextId;
      pending.set(id, resolve);
      ws.send(JSON.stringify({ id, method, params }));
    });

  await send("Runtime.enable");
  await new Promise((r) => setTimeout(r, 2000));

  await send("Runtime.evaluate", {
    expression: `document.getElementById('command-input').value='你好'; document.getElementById('command-form').requestSubmit();`,
    awaitPromise: true,
  });

  await new Promise((r) => setTimeout(r, 2000));

  const result = await send("Runtime.evaluate", {
    expression: `JSON.stringify({
      result: document.getElementById('command-result').textContent,
      history: document.getElementById('chat-history').innerText,
      llm: document.getElementById('llm-status').textContent
    })`,
    returnByValue: true,
  });

  const data = JSON.parse(result.result.result.value);
  const ok =
    data.result.includes("🎤 你好") &&
    data.history.includes("你好") &&
    data.history.includes("Agent") &&
    data.llm.length > 0;
  console.log(JSON.stringify(data, null, 2));
  ws.close();
  if (!ok) {
    console.error("UI BROWSER SMOKE FAILED: chat box did not show a command result");
    process.exit(1);
  }
  console.log("UI BROWSER SMOKE PASS");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
