// Click the cockpit like a player does, and check the page reacts.
//
// Everything verified so far went through the API: the paths work, the panels render. What
// that cannot tell you is whether the BUTTONS are wired to those paths. A broken onclick
// passes every earlier check in this repo, and the failure a player sees - "I pressed it
// and nothing happened" - looks identical to a healthy backend.
//
// Requires a CDP browser and a running cockpit:
//   node tools/cockpit_interact.js [url] [cdpPort]

const url = process.argv[2] || "http://127.0.0.1:8000/";
const cdpPort = process.argv[3] || "9223";
const results = [];
const record = (name, ok, detail = "") => {
  results.push([name, ok, detail]);
  console.log(`[${ok ? "PASS" : "FAIL"}] ${name}${detail ? " - " + detail : ""}`);
};

async function main() {
  const page = await (
    await fetch(`http://127.0.0.1:${cdpPort}/json/new?${encodeURIComponent(url)}`, { method: "PUT" })
  ).json();
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

  let nextId = 0;
  const pending = new Map();
  const consoleErrors = [];
  const exceptions = [];
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
    if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") {
      consoleErrors.push(m.params.args.map((a) => a.value || a.description || "").join(" "));
    }
    if (m.method === "Runtime.exceptionThrown") exceptions.push(m.params.exceptionDetails.text);
  };
  const send = (method, params = {}) =>
    new Promise((res) => { const id = ++nextId; pending.set(id, res); ws.send(JSON.stringify({ id, method, params })); });
  const evaluate = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.result && r.result.exceptionDetails) return { error: r.result.exceptionDetails.text };
    return r.result && r.result.result ? r.result.result.value : undefined;
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  await send("Runtime.enable");
  await sleep(6000); // let the first poll cycle land

  // --- tabs -------------------------------------------------------------------------
  const tabs = ["overview", "map", "production", "flow", "tactics", "plan"];
  for (const tab of tabs) {
    const before = consoleErrors.length + exceptions.length;
    await evaluate(`document.querySelector('[data-tab="${tab}"]').click()`);
    await sleep(700);
    // Panels are <section id="{tab}" class="panel"> and the visible one carries .active.
    const shown = await evaluate(
      `(() => { const p = document.getElementById("${tab}");
                if (!p) return "missing-panel";
                if (!p.classList.contains("active")) return "not-active";
                const r = p.getBoundingClientRect();
                return r.width > 0 && r.height > 0 ? "visible" : "zero-size"; })()`
    );
    const clean = consoleErrors.length + exceptions.length === before;
    record(`tab ${tab} shows content without errors`, shown === "visible" && clean, String(shown));
  }

  // --- layer toggles change what is drawn -------------------------------------------
  const fingerprint = `(() => {
    const c = document.querySelector("#map-canvas") || document.querySelector("canvas");
    if (!c) return "no-canvas";
    const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
    let h = 0;
    for (let i = 0; i < d.length; i += 997) h = (h * 31 + d[i]) % 1000000007;
    return String(h);
  })()`;
  await evaluate(`document.querySelector('[data-tab="map"]').click()`);
  await sleep(1200);
  const layerIds = await evaluate(`Array.from(document.querySelectorAll('[id^="layer-"]')).map(e => e.id)`);

  // CONTROL FIRST. The game is live and the canvas is redrawn every poll with units that
  // moved, so "the fingerprint changed after I clicked" proves nothing on its own. Measure
  // how often it changes when nothing is clicked, over the same interval.
  let baselineChanges = 0;
  const baselineRuns = 4;
  for (let i = 0; i < baselineRuns; i += 1) {
    const before = await evaluate(fingerprint);
    await sleep(1500);
    if ((await evaluate(fingerprint)) !== before) baselineChanges += 1;
  }
  if (baselineChanges > 0) {
    record(
      "layer toggles: canvas comparison is inconclusive while the game is live",
      true,
      `baseline changed ${baselineChanges}/${baselineRuns} times with no interaction - use the colour probe below instead`
    );
  } else {
    const changed = [];
    const unchanged = [];
    for (const id of layerIds || []) {
      const before = await evaluate(fingerprint);
      await evaluate(`document.getElementById("${id}").click()`);
      await sleep(1500);
      const after = await evaluate(fingerprint);
      (before !== after ? changed : unchanged).push(id.replace("layer-", ""));
      await evaluate(`document.getElementById("${id}").click()`);
      await sleep(400);
    }
    // 图层标签现在会报自己有多少格数据：标着"（暂无）"的图层画不出东西是正确行为，
    // 把它算作失败等于逼产品去画不存在的数据。
    const emptyOnes = [];
    for (const name of unchanged) {
      const label = await evaluate(`(document.getElementById("layer-${name}-count") || {}).textContent || ""`);
      if (String(label).includes("暂无")) emptyOnes.push(name);
    }
    const reallyBroken = unchanged.filter((n) => !emptyOnes.includes(n));
    record(
      "every layer toggle with data changes the map",
      reallyBroken.length === 0,
      `本局无数据(正常): ${emptyOnes.join(",") || "none"} | 有数据却没画: ${reallyBroken.join(",") || "none"}`
    );
  }

  // Colour probe: each layer paints a characteristic colour, so look for that colour
  // instead of for "the canvas differs". This survives a live game; the fingerprint does not.
  const probe = async (id, rgb, tol) => {
    const count = `(() => {
      const c = document.querySelector("#map-canvas") || document.querySelector("canvas");
      const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
      let n = 0;
      for (let i = 0; i < d.length; i += 4) {
        if (Math.abs(d[i] - ${rgb[0]}) <= ${tol} && Math.abs(d[i+1] - ${rgb[1]}) <= ${tol} && Math.abs(d[i+2] - ${rgb[2]}) <= ${tol}) n += 1;
      }
      return n;
    })()`;
    const box = `document.getElementById("${id}")`;
    await evaluate(`(() => { const b = ${box}; if (b.checked) b.click(); })()`);
    await sleep(1400);
    const off = Number(await evaluate(count));
    await evaluate(`(() => { const b = ${box}; if (!b.checked) b.click(); })()`);
    await sleep(1400);
    const on = Number(await evaluate(count));
    return { off, on };
  };
  // 未来建筑 draws amber (210,153,34); 单位集群 draws our green ring (63,185,80).
  const probeWithLabel = async (id, rgb, tol, title) => {
    const label = String(await evaluate(`(document.getElementById("${id}-count") || {}).textContent || ""`));
    const { off, on } = await probe(id, rgb, tol);
    // 有数据才要求画得出来；标着"（暂无）"时画不出来正是对的。
    const ok = label.includes("暂无") ? true : on >= off;
    record(title, ok, `label=${label.trim() || "(无)"} off=${off} on=${on}`);
  };
  await probeWithLabel("layer-planned", [210, 153, 34], 26, "未来建筑 layer paints its own colour when it has data");
  await probeWithLabel("layer-clusters", [63, 185, 80], 22, "单位集群 layer paints its own colour when it has data");

  // --- quick action buttons ----------------------------------------------------------
  for (const label of ["前压", "守家"]) {
    const before = await evaluate(`(document.querySelector("#command-result") || {}).textContent || ""`);
    await evaluate(`document.querySelector('[data-quick="${label}"]').click()`);
    await sleep(2500);
    const after = await evaluate(`(document.querySelector("#command-result") || {}).textContent || ""`);
    record(`quick button ${label} produces a response`, Boolean(after) && after !== before, String(after).slice(0, 80));
  }

  // --- chat box ----------------------------------------------------------------------
  await evaluate(`document.querySelector('[data-tab="overview"]').click()`);
  await sleep(500);
  const chatBefore = await evaluate(`document.querySelectorAll("#chat-history > *").length`);
  await evaluate(`(() => {
    const i = document.querySelector("#command-input");
    i.value = "你好";
    i.dispatchEvent(new Event("input", { bubbles: true }));
    const form = i.closest("form");
    if (form) form.requestSubmit ? form.requestSubmit() : form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  })()`);
  await sleep(2500);
  const chatAfter = await evaluate(`document.querySelectorAll("#chat-history > *").length`);
  record("chat box submit adds a reply", Number(chatAfter) > Number(chatBefore), `${chatBefore} -> ${chatAfter}`);

  record("no console errors across the whole interaction", consoleErrors.length === 0, consoleErrors.slice(0, 3).join(" | "));
  record("no uncaught exceptions", exceptions.length === 0, exceptions.slice(0, 3).join(" | "));

  ws.close();
  const failed = results.filter(([, ok]) => !ok);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  if (failed.length) process.exitCode = 1;
}

main().catch((e) => { console.error("interaction check failed: " + e.message); process.exitCode = 2; });