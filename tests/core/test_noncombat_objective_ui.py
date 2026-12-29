"""Actual formatter behavior; changing targets does not claim a cleared area."""

import json
import shutil
import subprocess
from pathlib import Path


def test_noncombat_observation_and_search_explain_presence_honestly():
    node = shutil.which("node")
    assert node is not None
    source = (Path(__file__).parents[2] / "browser/static/format.js").as_uri()
    script = f"""import assert from 'node:assert/strict';
import {{formatBattleDecision as f}} from {json.dumps(source)};
const watching=f({{reason:'advantage',objective_status:'observing_noncombat'}});
const searching=f({{reason:'reinforce_forward',objective_status:'search_noncombat'}});
assert.match(watching,/非武装.*观察/);
assert.match(searching,/保留敌情.*其他目标/);
assert.doesNotMatch(watching+searching,/清空|消灭|区域可见为空/);
assert.match(f({{reason:'local_force_disadvantage',objective_status:'search_noncombat'}}),/撤回整备/);
assert.match(f({{reason:'defend_home',objective_status:'search_noncombat'}}),/优先回防/);
"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8"
    )
    assert result.returncode == 0, result.stdout + result.stderr
