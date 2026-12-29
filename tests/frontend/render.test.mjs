/* 前端渲染转义闸（006 P0-5）。

喂给真实渲染函数的恶意字符串不能变成标记。断言的是"输出里没有未转义的标记"，
而不是"每个插值都调了 escapeHtml"——后者换个写法就能骗过去。

没有 DOM 就搭一个最小 stub：这些渲染函数只用到 getElementById / createElement。
*/
import assert from "node:assert/strict";

const TEXT_XSS = '<img src=x onerror="alert(1)">';
const ATTR_XSS = '" onmouseover="alert(1)';

const rendered = new Map();

function elementFor(id) {
  if (!rendered.has(id)) {
    rendered.set(id, {
      id,
      innerHTML: "",
      textContent: "",
      className: "",
      style: {},
      dataset: {},
      hidden: false,
      classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
      appendChild() {},
      insertBefore() {},
      remove() {},
      setAttribute() {},
      addEventListener() {},
      querySelectorAll: () => [],
      children: [],
      firstChild: null,
    });
  }
  return rendered.get(id);
}

globalThis.document = { getElementById: elementFor, createElement: () => elementFor(`created-${rendered.size}`) };
globalThis.window = { addEventListener() {} };

const state = await import("../../browser/static/state.js");
const planning = await import("../../browser/static/planning.js");

function flowPayload() {
  return {
    strategies: [
      {
        instance_id: TEXT_XSS,
        status: ATTR_XSS,
        active_step: TEXT_XSS,
        step_transition_count: 2,
        last_exit: { kind: TEXT_XSS, reason: TEXT_XSS },
        observed_events: [TEXT_XSS],
        last_actions: [{ action: TEXT_XSS, params: { target: { x: 1, y: 2 } } }],
        graph: {
          initial_step: TEXT_XSS,
          steps: [{ step_id: TEXT_XSS }],
          edges: [{ from: TEXT_XSS, to: TEXT_XSS, kind: ATTR_XSS, reason: TEXT_XSS }],
        },
      },
    ],
    groups: [{ group_id: TEXT_XSS, status: ATTR_XSS, unit_counts: { [TEXT_XSS]: 3 }, leased_units: [TEXT_XSS] }],
    events: {
      frame: [TEXT_XSS],
      units: { [TEXT_XSS]: [TEXT_XSS] },
      damage_sources: { [TEXT_XSS]: [TEXT_XSS] },
    },
  };
}

function assertClean(label, html) {
  assert.equal(typeof html, "string", `${label} 没有渲染出字符串`);
  assert.ok(!html.includes("<img"), `${label} 出现未转义的 <img：${html.slice(0, 240)}`);
  assert.ok(!html.includes('onmouseover="'), `${label} 属性值逃逸：${html.slice(0, 240)}`);
}

const flow = flowPayload();
state.renderState({ units: [
  { type_ref: "terran/marine", owner: 0 },
  { type_ref: "terran/scv", owner: 0 },
  { type_ref: "neutral/mineral_field", owner: -1 },
  { type_ref: "zerg/zergling", owner: 1 },
], buildings: [] });
assert.equal(elementFor("unit-count").textContent, 2);
assert.ok(elementFor("unit-summary").innerHTML.includes("terran/marine"));
assert.ok(!elementFor("unit-summary").innerHTML.includes("neutral/mineral_field"));
assert.ok(!elementFor("unit-summary").innerHTML.includes("zerg/zergling"));
state.renderFlow(flow);
state.renderEvents(flow);
state.renderCurrentStrategy(flow);
planning.renderPlan({
  summary_zh: TEXT_XSS,
  confidence: 0.5,
  rationale_zh: [TEXT_XSS],
  map_actions: [{ kind: ATTR_XSS, label_zh: TEXT_XSS, region_id: TEXT_XSS }],
  production_actions: [{ action: TEXT_XSS, type_ref: TEXT_XSS, reason: TEXT_XSS }],
});

let checked = 0;
for (const [id, el] of rendered) {
  if (!el.innerHTML) continue;
  assertClean(id, el.innerHTML);
  checked += 1;
}
assert.ok(checked >= 4, `只检查到 ${checked} 个渲染结果，stub 可能没接上`);
console.log(`render assertions passed (${checked} elements)`);
