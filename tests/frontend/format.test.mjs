/* Assertions for the cockpit's pure decision helpers (005 U1/U2).

   Run directly: node tests/frontend/format.test.mjs
   Also run by pytest through tests/frontend/test_frontend_format.py, so a regression in the
   cockpit's trust logic turns the normal gate red instead of silently shipping.
*/

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";

const SRC = fileURLToPath(new URL("../../browser/static/format.js", import.meta.url));
const source = await readFile(SRC, "utf8");

// The module must stay standalone: that is what makes it loadable (and testable) on its own.
assert.equal(/^\s*(import|export\s+\{[^}]*\}\s+from|require\()/m.test(source.replace(/^export (function|const)/gm, "")), false,
  "format.js must stay import-free so it can be asserted standalone");

const mod = await import("data:text/javascript;base64," + Buffer.from(source, "utf8").toString("base64"));
const { isDemoState, connectionState, formatApplyErrors, applyErrorSignature, buildAlerts, stateError,
  summarizeResult, describePlanApply, describeMacroOutcome, describeGameStatus,
  formatEventName, formatTypeRef, formatProjectionWarnings, plannedBuildingsToDraw,
  clustersToDraw, flowGraphRows, layerCounts, layerCountLabel, collapsibleStartsOpen } = mod;

let checks = 0;
const check = (name, fn) => { fn(); checks += 1; void name; };

check("show active objectives and split detachments without masking defense", () => {
  const field = {phase: "attack", front: 17, site: "memory", scouting: 2, lagging: 1, reinforcing: 4};
  const label = mod.formatBattleDecision({field, reason:"reinforce_after_losses"});
  assert.match(label, /复核建筑旧址.*编组 17 人.*增援途中 4 人.*侦察 2 人.*滞后归队 1 人/);
  assert.doesNotMatch(label, /重损|已消灭/);
  assert.match(mod.formatBattleDecision({field, reason:"defend_home"}), /回防/);
  assert.match(mod.formatBattleDecision({field, reason:"local_force_disadvantage"}), /撤回/);
});

check("HUD and cockpit count only friendly units", () => {
  assert.deepEqual(mod.ownUnits({ units: [{ owner: 0 }, { owner: -1 }, { owner: 1 }] }), [{ owner: 0 }]);
  assert.deepEqual(mod.ownUnits(null), []);
});

check("isDemoState only trusts the source marker", () => {
  assert.equal(isDemoState({ source: "fake" }), true);
  assert.equal(isDemoState({ source: "live" }), false);
  assert.equal(isDemoState({}), false);
  assert.equal(isDemoState(null), false);
});

check("a failed request is offline", () => {
  const c = connectionState(null);
  assert.equal(c.online, false);
  assert.equal(c.kind, "offline");
  assert.equal(c.demo, false);
});

check("fake payloads are never reported as online", () => {
  const c = connectionState({ source: "fake", running: false, players: { 0: { minerals: 500 } } });
  assert.equal(c.demo, true);
  assert.notEqual(c.kind, "online");
  assert.match(c.detail, /演示/);
});

check("a reachable API with no game is not online either", () => {
  const c = connectionState({ running: false });
  assert.equal(c.kind, "waiting");
  assert.equal(c.demo, false);
});

check("a real running snapshot is online", () => {
  const c = connectionState({ running: true, game_time: 12.5 });
  assert.equal(c.kind, "online");
  assert.equal(c.online, true);
  assert.equal(c.demo, false);
});

check("a published start failure outranks demo data and is never silent", () => {
  const state = { source: "error", error: "StarCraft II not found at C:/x", running: false };
  assert.equal(stateError(state), "StarCraft II not found at C:/x");
  const c = connectionState(state);
  assert.equal(c.kind, "offline");
  assert.equal(c.label, "启动失败");
  assert.match(c.detail, /StarCraft II not found/);
  const alerts = buildAlerts({ state, health: null });
  assert.equal(alerts[0].kind, "error");
  assert.match(alerts[0].text, /StarCraft II not found/);
  assert.equal(stateError({}), "");
  assert.equal(stateError(null), "");
});

check("apply errors are newest-first, capped, and never lose the reason", () => {
  const errors = [
    { game_time: 1.0, kind: "move", unit_refs: ["a"], reason: "first" },
    { game_time: 2.0, kind: "attack", unit_refs: ["a", "b"], reason: "second" },
    { game_time: 3.0, kind: "build", unit_refs: [], reason: "third" },
    { game_time: 4.0, kind: "train", reason: "fourth" },
  ];
  const out = formatApplyErrors(errors, 3);
  assert.equal(out.length, 3);
  assert.equal(out[0].reason, "fourth");
  assert.equal(out[2].reason, "second");
  assert.match(out[2].text, /2\.0s/);
  assert.match(out[2].text, /2 个单位/);
  assert.match(out[2].text, /second/);
});

check("apply errors survive missing fields", () => {
  const out = formatApplyErrors([{}]);
  assert.equal(out.length, 1);
  assert.match(out[0].text, /指令/);
  assert.match(out[0].text, /未生效/);
  assert.deepEqual(formatApplyErrors(undefined), []);
  assert.deepEqual(formatApplyErrors("not a list"), []);
});

check("the signature is stable per failure and moves when a new one arrives", () => {
  const a = [{ game_time: 1, kind: "move", reason: "x" }];
  const b = [{ game_time: 1, kind: "move", reason: "x" }, { game_time: 2, kind: "move", reason: "y" }];
  assert.equal(applyErrorSignature(a), applyErrorSignature([...a]));
  assert.notEqual(applyErrorSignature(a), applyErrorSignature(b));
  assert.equal(applyErrorSignature([]), "");
  assert.equal(applyErrorSignature(null), "");
});

check("a clean live frame raises no alert", () => {
  assert.deepEqual(buildAlerts({ state: { running: true }, health: { status: "ok" } }), []);
  assert.deepEqual(buildAlerts({}), []);
  assert.deepEqual(buildAlerts(), []);
});

check("demo data always raises a visible alert", () => {
  const alerts = buildAlerts({ state: { source: "fake" }, health: { status: "ok" } });
  assert.equal(alerts.length, 1);
  assert.equal(alerts[0].kind, "demo");
  assert.match(alerts[0].text, /演示数据/);
});

check("a refused command always reaches the player, with its reason", () => {
  const alerts = buildAlerts({
    state: { running: true },
    health: { status: "ok", apply_errors: [{ game_time: 9.5, kind: "attack", reason: "no own unit matched unit_refs" }], apply_error_count: 7 },
  });
  assert.equal(alerts.length, 1);
  assert.equal(alerts[0].kind, "apply-error");
  assert.match(alerts[0].text, /no own unit matched unit_refs/);
  assert.match(alerts[0].text, /7/);
});

check("demo and refusal can coexist", () => {
  const alerts = buildAlerts({
    state: { source: "fake" },
    health: { apply_errors: [{ reason: "boom" }] },
  });
  assert.deepEqual(alerts.map((a) => a.kind), ["demo", "apply-error"]);
});

check("validation detail outranks the generic failure message (U6 regression)", () => {
  // This exact shape is what /api/command returns for a rejected flow patch.
  assert.match(summarizeResult({ ok: false, edit: { ok: false, errors: ["step missing", "bad ref"] } }), /step missing/);
  assert.match(summarizeResult({ ok: false, edit: { ok: false, errors: ["step missing"] } }), /没有通过校验/);
  // A plain failure still falls back, and an empty failure still says something.
  assert.equal(summarizeResult({ ok: false, error: "boom" }), "boom");
  assert.equal(summarizeResult({ ok: false }), "操作失败");
  assert.equal(summarizeResult(null), "没有响应");
  assert.equal(summarizeResult({ action: "chat", reply: "hi" }), "hi");
  assert.equal(summarizeResult({ action: "flow_patch" }), "好的，已经切换策略");
});

check("applying zero suggestions is never reported as success (U5)", () => {
  const none = describePlanApply({ ok: true, applied: [] });
  assert.equal(none.level, "info");
  assert.equal(/应用完成/.test(none.text), false);
  assert.match(none.text, /没有可应用的建议/);

  assert.equal(describePlanApply({ ok: false, error: "no plan" }).level, "error");
  assert.match(describePlanApply({ ok: false, error: "no plan" }).text, /no plan/);
  assert.equal(describePlanApply(null).level, "error");

  const partial = describePlanApply({ ok: true, applied: [{ kind: "train", result: { ok: false, error: "no producer" } }, { kind: "build", result: { ok: true } }] });
  assert.match(describePlanApply({ok:false, status:"partial", applied:[{result:{ok:true}}, {result:{ok:false,error:"兵营未就绪"}}]}).text, /受理 1 条.*兵营未就绪/);
  assert.match(describePlanApply({ok:false, status:"unknown"}).text, /未确认/);
  assert.equal(partial.level, "error");
  assert.match(partial.text, /no producer/);

  const good = describePlanApply({ ok: true, applied: [{ kind: "train", result: { ok: true } }] });
  assert.equal(good.level, "success");
  assert.match(good.text, /1 条/);
});

check("a macro toggle the server did not confirm rolls back (U8)", () => {
  const on = describeMacroOutcome({ ok: true, enabled: true }, true);
  assert.deepEqual([on.level, on.enabled, on.status], ["success", true, "已开启"]);
  const off = describeMacroOutcome({ ok: true, enabled: false }, false);
  assert.deepEqual([off.level, off.enabled, off.status], ["success", false, "已关闭"]);

  // Unconfigured handler: /api/macro answers {ok:false, error:...} and the box must go back.
  const failed = describeMacroOutcome({ ok: false, error: "macro handler not configured" }, true);
  assert.equal(failed.level, "error");
  assert.equal(failed.enabled, false);
  assert.equal(failed.status, "已关闭");
  assert.match(failed.text, /macro handler not configured/);

  // Network failure (null) and a reply without the field both count as unconfirmed.
  assert.equal(describeMacroOutcome(null, true).enabled, false);
  assert.equal(describeMacroOutcome({ ok: true }, false).enabled, true);
  assert.equal(describeMacroOutcome({ ok: true }, false).level, "error");
});
check("game status decides what the buttons may do (U4/U10)", () => {
  // Single-process mode: neither button may pretend to work.
  const single = describeGameStatus({ running: false, service: false });
  assert.equal(single.canStart, false);
  assert.equal(single.canStop, false);
  assert.match(single.text, /--service/);

  const idle = describeGameStatus({ running: false, service: true });
  assert.deepEqual([idle.canStart, idle.canStop], [true, false]);

  const running = describeGameStatus({ running: true, service: true, frames: 84 });
  assert.deepEqual([running.canStart, running.canStop], [false, true]);
  assert.match(running.text, /84/);

  // A crashed game must be reported, not silently look idle.
  const failed = describeGameStatus({ running: false, service: true, finished: true, error: "map not found" });
  assert.equal(failed.kind, "failed");
  assert.match(failed.text, /map not found/);
  assert.equal(failed.canStart, true);

  const finished = describeGameStatus({ running: false, service: true, finished: true, error: null });
  assert.equal(finished.kind, "finished");

  const dead = describeGameStatus(null);
  assert.deepEqual([dead.canStart, dead.canStop], [false, false]);
});
check("event names and type refs are presented in Chinese (U7)", () => {
  assert.equal(formatEventName("enemy_lost"), "击杀敌方单位");
  assert.equal(formatEventName("took_damage"), "受到伤害");
  // An unknown event keeps its raw name: invisible is worse than ugly.
  assert.equal(formatEventName("brand_new_event"), "brand_new_event");
  assert.equal(formatEventName(undefined), "");
  assert.equal(formatTypeRef("terran/marine", { "terran/marine": "陆战队员" }), "陆战队员");
  assert.equal(formatTypeRef("terran/marine", {}), "terran/marine");
  assert.equal(formatTypeRef("terran/marine", null), "terran/marine");
});

check("projection warnings are readable, including admitted model gaps (U12)", () => {
  const out = formatProjectionWarnings([
    "supply blocked at 42.0",
    "model gap: warp_gate_warp_in_times_unknown (at 12.0)",
    "model gap: something_new (at 3.0)",
    "totally unexpected",
  ]);
  assert.deepEqual(out.map((w) => w.kind), ["supply", "model-gap", "model-gap", "other"]);
  assert.match(out[0].text, /补给受阻/);
  assert.match(out[0].text, /42/);
  assert.match(out[1].text, /折跃门/);
  assert.match(out[2].text, /something_new/);
  assert.equal(out[3].text, "totally unexpected");
  assert.deepEqual(formatProjectionWarnings(undefined), []);
});

check("planned buildings: only drawable, still-future ones are drawn", () => {
  const planned = [
    { time: 10, type_ref: "terran/supply_depot", placement: { x: 5, y: 6, size: 2 } },   // past
    { time: 40, type_ref: "terran/barracks", placement: { x: 20, y: 21, size: 3 } },     // future
    { time: 50, type_ref: "terran/refinery", placement: null },                          // no site
    { time: 60, type_ref: "terran/factory" },                                            // no placement key
  ];
  const drawn = plannedBuildingsToDraw(planned, 30);
  assert.equal(drawn.length, 1, "a plan without a site, and one already in the past, must not be drawn");
  assert.equal(drawn[0].typeRef, "terran/barracks");
  assert.deepEqual([drawn[0].x, drawn[0].y, drawn[0].size], [20, 21, 3]);
  assert.equal(drawn[0].etaSeconds, 10, "the label must say how far off it is, not the absolute game time");
});

check("planned buildings: junk input draws nothing rather than throwing", () => {
  assert.deepEqual(plannedBuildingsToDraw(undefined, 0), []);
  assert.deepEqual(plannedBuildingsToDraw(null, 0), []);
  assert.deepEqual(plannedBuildingsToDraw([{ time: 5 }], 0), []);
  assert.deepEqual(plannedBuildingsToDraw([{ time: 5, placement: { x: "a", y: 2 } }], 0), []);
});

check("planned buildings: a missing size still yields a drawable footprint", () => {
  const drawn = plannedBuildingsToDraw([{ time: 9, type_ref: "x/y", placement: { x: 1, y: 2 } }], 0);
  assert.equal(drawn[0].size, 1, "size 0 would draw nothing at all, which reads as 'no plan'");
});


check("clusters: sides stay separate and malformed centres are dropped", () => {
  const drawn = clustersToDraw({
    own: [{ x: 10, y: 20 }, { x: NaN, y: 3 }],
    enemy: [{ x: 90, y: 80 }, null, { y: 5 }],
  });
  assert.deepEqual(drawn, [
    { side: "own", x: 10, y: 20 },
    { side: "enemy", x: 90, y: 80 },
  ], "a centre without usable coordinates must not be drawn at the origin");
});

check("clusters: missing or junk payload draws nothing rather than throwing", () => {
  assert.deepEqual(clustersToDraw(undefined), []);
  assert.deepEqual(clustersToDraw({}), []);
  assert.deepEqual(clustersToDraw({ own: "nope", enemy: 3 }), []);
});


check("flow graph: rows carry each step with its outgoing branches", () => {
  const graph = {
    initial_step: "open",
    steps: [{ step_id: "open" }, { step_id: "push" }, { step_id: "done" }],
    edges: [
      { from: "open", to: "push", kind: "advance", reason: "army_ready" },
      { from: "open", to: "done", kind: "exit", reason: "units_lost" },
      { from: "push", to: "done", kind: "exit", reason: "arrived" },
    ],
  };
  const rows = flowGraphRows(graph, "push", { kind: "exit", reason: "units_lost" });
  assert.equal(rows.length, 3);
  assert.equal(rows[0].stepId, "open");
  assert.equal(rows[0].initial, true, "the entry step must be marked, or the graph has no start");
  assert.equal(rows[0].edges.length, 2);
  assert.equal(rows[1].active, true, "the running step must be marked");
  assert.equal(rows[2].edges.length, 0, "a terminal step has no outgoing edges");
});

check("flow graph: the edge matching the last exit is the one marked taken", () => {
  const graph = {
    initial_step: "a",
    steps: [{ step_id: "a" }],
    edges: [
      { from: "a", to: "b", kind: "exit", reason: "units_lost" },
      { from: "a", to: "c", kind: "exit", reason: "timeout" },
    ],
  };
  const taken = flowGraphRows(graph, "a", { kind: "exit", reason: "timeout" })[0].edges;
  assert.deepEqual(taken.map((e) => e.taken), [false, true],
    "marking every exit edge would answer \"why did it leave\" with \"take your pick\"");
  const none = flowGraphRows(graph, "a", null)[0].edges;
  assert.deepEqual(none.map((e) => e.taken), [false, false]);
});

check("flow graph: a missing or empty graph renders nothing rather than throwing", () => {
  assert.deepEqual(flowGraphRows(undefined, "a", null), []);
  assert.deepEqual(flowGraphRows({}, "a", null), []);
  assert.deepEqual(flowGraphRows({ steps: [] }, "a", null), []);
});


check("layer counts: an empty overlay reports zero rather than staying silent", () => {
  const empty = layerCounts({ clusters: { own: [], enemy: [] } }, { planned_buildings: [] });
  assert.deepEqual(empty, { planned: 0, clusters: 0 },
    "a toggle that paints nothing must be able to say so, or it reads as broken");
});

check("layer counts: clusters count both sides, planned counts entries", () => {
  const counts = layerCounts(
    { clusters: { own: [{ x: 1, y: 1 }, { x: 2, y: 2 }], enemy: [{ x: 9, y: 9 }] } },
    { planned_buildings: [{ time: 5 }, { time: 9 }] },
  );
  assert.deepEqual(counts, { planned: 2, clusters: 3 });
});

check("layer counts: junk or missing payloads count as zero, never throw", () => {
  assert.deepEqual(layerCounts(undefined, undefined), { planned: 0, clusters: 0 });
  assert.deepEqual(layerCounts({}, {}), { planned: 0, clusters: 0 });
  assert.deepEqual(layerCounts({ clusters: "no" }, { planned_buildings: 3 }), { planned: 0, clusters: 0 });
});

check("layerCountLabel says empty out loud", () => {
  // 图层打开却什么也没画时，玩家要能分清"这局没有这种数据"和"这个开关坏了"。
  assert.equal(layerCountLabel(0), "（暂无）");
  assert.equal(layerCountLabel(undefined), "（暂无）");
  assert.equal(layerCountLabel(null), "（暂无）");
  assert.equal(layerCountLabel(2), " (2)");
  assert.equal(layerCountLabel(1207), " (1207)");
});

check("collapsibleStartsOpen decides by width", () => {
  // 720px 以下收拢：750px 视口里文档高度接近视口三倍，滚动是最贵的成本。
  assert.equal(collapsibleStartsOpen(750), true);
  assert.equal(collapsibleStartsOpen(719), false);
  assert.equal(collapsibleStartsOpen(undefined), false);
  assert.equal(collapsibleStartsOpen("480"), false);
});




check("local placement validation is translated without claiming SC2 rejected it", () => {
  const reason = "builder start overlaps observed ground footprint; bounded retry waits for movement";
  const health = {apply_errors:[{game_time:221.6,kind:"build",type_ref:"terran/supply_depot",reason}],apply_error_count:46};
  const rows = formatApplyErrors(health.apply_errors);
  assert.equal(rows[0].reason, reason, "retain raw diagnostic identity");
  assert.match(rows[0].text, /建造工人.*受阻/);
  const alerts=buildAlerts({state:{running:true},health});
  assert.match(alerts[0].text,/46/);
  assert.doesNotMatch(alerts[0].text,/游戏拒绝执行/);
});

check("native SC2 rejection details remain visible", () => {
  const reason="SC2 拒绝执行 TERRANBUILD_BARRACKS：CantFindPlacementLocation";
  const rows=formatApplyErrors([{kind:"build",reason}]);
  assert.match(rows[0].text,/CantFindPlacementLocation/);
});

check("real replies preserve counts, queue state and validation reasons", () => {
  for (const [action,reply] of [["query_state","人口 43/62"], ["runtime_op","已撤回 8 个单位"], ["runtime_op","9 个已排队"], ["preview","尚未执行"]]) {
    assert.equal(summarizeResult({action, reply}), reply);
  }
  assert.equal(summarizeResult({action:"rejected", ok:false, error:"对局已变化"}), "对局已变化");
  assert.match(summarizeResult({ok:false,reply:"已受理", edit:{ok:false,errors:["种族不符"]}}), /种族不符/);
});

console.log("frontend format assertions passed: " + checks + " groups");
