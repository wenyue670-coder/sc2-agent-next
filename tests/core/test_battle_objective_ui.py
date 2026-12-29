import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_goal_search_explains_uncertainty_and_does_not_override_retreat_or_defense():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed for the existing browser modules")
    assert node is not None
    source = (Path(__file__).parents[2] / "browser/static/format.js").as_uri()
    script = f"""import assert from "node:assert/strict";
import {{formatBattleDecision as format}} from {json.dumps(source)};
assert.match(format({{reason:"probe_unseen",objective_status:"search_unconfirmed"}}),/尚未确认.*侦察/);
assert.match(format({{reason:"advantage",objective_status:"search_visible_empty"}}),/原目标.*可见为空/);
assert.match(format({{reason:"advantage",objective_status:"retarget_observed"}}),/已知敌方/);
assert.match(format({{reason:"local_force_disadvantage",objective_status:"search_unconfirmed"}}),/撤回整备/);
assert.match(format({{reason:"defend_home",objective_status:"search_visible_empty"}}),/优先回防/);
assert.match(format({{reason:"advantage",objective_status:"<img src=x>"}}),/准备进攻/);
assert.equal(format(null),"正在评估局势");"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    assert result.returncode == 0, result.stderr
