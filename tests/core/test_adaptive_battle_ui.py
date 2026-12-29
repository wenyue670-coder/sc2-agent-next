import json
import shutil
import subprocess
from pathlib import Path

import pytest


def test_decision_labels_explain_the_real_policy_reasons():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed for the existing browser modules")
    assert node is not None
    root = Path(__file__).resolve().parents[2]
    source = (root / "browser/static/format.js").as_uri()
    script = f"""import assert from "node:assert/strict";
import {{formatBattleDecision}} from {json.dumps(source)};
assert.match(formatBattleDecision({{reason:"local_force_disadvantage",required_wave:12}}),/撤回整备.*12/);
assert.match(formatBattleDecision({{reason:"reinforce_after_losses",required_wave:20}}),/上一波重损.*20/);
assert.match(formatBattleDecision({{reason:"defend_home",required_wave:3}}),/优先回防/);
assert.match(formatBattleDecision({{reason:"probe_unseen",required_wave:8}}),/敌情不足/);
assert.equal(formatBattleDecision({{reason:"<img src=x>"}}),"正在评估局势");
assert.equal(formatBattleDecision(null),"正在评估局势");"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script], cwd=root, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
