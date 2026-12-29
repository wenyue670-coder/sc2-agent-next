"""The explanation describes current pursuit without claiming clearance."""

import json
import shutil
import subprocess
from pathlib import Path


def test_pursuit_explanation_preserves_defence_and_retreat_priority():
    node = shutil.which("node")
    assert node is not None
    source = (Path(__file__).parents[2] / "browser/static/format.js").as_uri()
    script = f"""import assert from 'node:assert/strict';
import {{formatBattleDecision as f}} from {json.dumps(source)};
for (const reason of ['advantage','reinforce_forward']) {{
  const text=f({{reason,objective_status:'pursue_visible_economy'}});
  assert.match(text,/接近.*已见.*经济目标/);
  assert.doesNotMatch(text,/清空|消灭|已击杀|确保安全/);
}}
assert.match(f({{reason:'local_force_disadvantage',objective_status:'pursue_visible_economy'}}),/撤回/);
assert.match(f({{reason:'defend_home',objective_status:'pursue_visible_economy'}}),/回防/);
"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stdout + result.stderr
