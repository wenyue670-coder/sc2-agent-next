"""T23: projection assumptions are published with the payload and rendered honestly.

The backend states what the projection does and does not simulate; the cockpit only displays
those strings (escaped) next to the existing warnings/model limits.  It must never recompute
policy or economy in the frontend, and old payloads without ``assumptions`` keep working.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.live_pipeline import LivePipelineConfig
from core.projection import compute_projection
from core.serialization import projection_payload
from mechanics import get_mechanics
from planner import ProductionSpec, simulate
from tests.support.repair_fixtures import CATALOG, building, state, unit

ROOT = Path(__file__).resolve().parents[2]
STATE_JS = ROOT / "browser" / "static" / "state.js"

REQUIRED_KEYS = {
    "minerals",
    "vespene",
    "supply_used",
    "supply_cap",
    "warnings",
    "model_limits",
    "planned_buildings",
}


def _world():
    return state(
        minerals=200,
        gas=0,
        used=14,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[building("cc", "terran/command_center"), building("bar", "terran/barracks")],
    )


def _payload(macro_enabled: bool) -> dict:
    config = LivePipelineConfig(race="terran", macro_enabled=macro_enabled, projection_horizon=30.0)
    return compute_projection(_world(), CATALOG, config)


def test_disabled_mode_states_what_is_not_simulated() -> None:
    payload = _payload(macro_enabled=False)
    assumptions = payload["assumptions"]
    assert isinstance(assumptions, list) and assumptions
    assert all(isinstance(item, str) and item for item in assumptions)
    text = "".join(assumptions)
    assert "未添加自动运营新订单" in text
    assert "沿用当前快照已有生产" in text
    assert "精确预测" not in text


def test_enabled_mode_states_the_subset_policy_and_its_gaps() -> None:
    payload = _payload(macro_enabled=True)
    assumptions = payload["assumptions"]
    assert isinstance(assumptions, list) and assumptions
    text = "".join(assumptions)
    assert "造工" in text and "补给" in text and "气矿" in text
    assert "未包含完整造兵、科技与扩张计划" in text
    assert "精确预测" not in text


def test_payload_keeps_the_old_contract_and_direct_callers_stay_compatible() -> None:
    payload = _payload(macro_enabled=True)
    assert set(payload) >= REQUIRED_KEYS
    assert isinstance(payload["assumptions"], list)

    # projection_payload's old two-argument form keeps working; assumptions default to [].
    projection = simulate(_world(), ProductionSpec(modules=[]), get_mechanics("terran"), 10.0, CATALOG)
    old_style = projection_payload(projection, 10.0)
    assert set(old_style) >= REQUIRED_KEYS
    assert old_style["assumptions"] == []


def test_render_projection_warnings_displays_escaped_assumptions() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node unavailable; assumptions rendering needs a real JS runtime")
    assert node is not None
    # The harness needs no temp file: node -e runs the ES module body directly, which keeps
    # the test working even where the OS temp dir is sandboxed.
    script = _HARNESS.replace("__STATE_JS__", json.dumps(STATE_JS.as_uri()))
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, f"renderProjectionWarnings assertions failed:\n{proc.stdout}\n{proc.stderr}"
    assert "renderProjectionWarnings assertions passed" in proc.stdout


_HARNESS = r"""
import assert from "node:assert/strict";

const elements = new Map();
function elementFor(id) {
  if (!elements.has(id)) {
    elements.set(id, { id, innerHTML: "", textContent: "", hidden: false });
  }
  return elements.get(id);
}
globalThis.document = { getElementById: elementFor, createElement: () => elementFor("created") };
globalThis.window = { addEventListener() {} };

const state = await import(__STATE_JS__);
const warning = elementFor("projection-warnings");

// 1) Old payload without assumptions: existing lines still render, nothing bogus appears.
state.renderProjectionWarnings({
  warnings: ["supply blocked at 12.5"],
  model_limits: ["未建模：矿点距离与采集饱和曲线"],
});
assert.ok(warning.innerHTML.includes("补给受阻"), warning.innerHTML);
assert.ok(warning.innerHTML.includes("未建模"), warning.innerHTML);
assert.ok(!warning.innerHTML.includes("undefined"), warning.innerHTML);
assert.equal(warning.hidden, false);

// 2) Only assumptions: they must become visible lines.
warning.innerHTML = "";
const only = state.renderProjectionWarnings({ assumptions: ["未添加自动运营新订单；沿用当前快照已有生产"] });
assert.ok(only.some((item) => String(item.text).includes("未添加自动运营新订单")), JSON.stringify(only));
assert.ok(warning.innerHTML.includes("未添加自动运营新订单"), warning.innerHTML);
assert.equal(warning.hidden, false);

// 3) HTML special characters in an assumption are escaped, not injected as markup.
warning.innerHTML = "";
const evil = '<img src=x onerror="alert(1)"> & "quoted"';
state.renderProjectionWarnings({ assumptions: [evil] });
assert.ok(!warning.innerHTML.includes("<img"), warning.innerHTML);
assert.ok(warning.innerHTML.includes("&lt;img"), warning.innerHTML);
assert.ok(warning.innerHTML.includes("&amp;"), warning.innerHTML);
assert.ok(warning.innerHTML.includes("&quot;quoted&quot;"), warning.innerHTML);

// 4) Assumptions, warnings and model limits are all visible together.
warning.innerHTML = "";
state.renderProjectionWarnings({
  assumptions: ["仅按造工/补给/气矿政策推演"],
  warnings: ["supply blocked at 3.0"],
  model_limits: ["未建模：反应堆/多列并行生产"],
});
assert.ok(warning.innerHTML.includes("仅按造工/补给/气矿政策推演"), warning.innerHTML);
assert.ok(warning.innerHTML.includes("补给受阻"), warning.innerHTML);
assert.ok(warning.innerHTML.includes("未建模：反应堆"), warning.innerHTML);

// 5) Missing fields never throw for the old payload shapes.
warning.innerHTML = "";
assert.deepEqual(state.renderProjectionWarnings({}), []);
assert.equal(warning.hidden, true);
assert.deepEqual(state.renderProjectionWarnings(null), []);

console.log("renderProjectionWarnings assertions passed");
"""
