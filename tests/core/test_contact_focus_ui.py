"""The explanation describes contact confirmation without claiming clearance."""

import json
import shutil
import subprocess
from pathlib import Path


def test_contact_explanation_preserves_defence_and_retreat_priority():
    node = shutil.which("node")
    assert node is not None
    source = (Path(__file__).parents[2] / "browser/static/format.js").as_uri()
    script = f"""import assert from 'node:assert/strict';
import {{formatBattleDecision as f}} from {json.dumps(source)};
for (const reason of ['advantage','reinforce_forward']) {{
  const text=f({{reason,objective_status:'focus_observed_contact'}});
  assert.match(text,/锁定.*可见接触.*交战/);
  assert.doesNotMatch(text,/清空|消灭|已击杀|确保安全/);
}}
assert.match(f({{reason:'local_force_disadvantage',objective_status:'focus_observed_contact'}}),/撤回/);
assert.match(f({{reason:'defend_home',objective_status:'focus_observed_contact'}}),/回防/);
"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stdout + result.stderr
