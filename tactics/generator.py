"""Generate executable Flow StrategySpec from natural-language tactics.

The generated artifact is the same JSON ``StrategySpec`` used by the Flow
compiler, so every generated tactic can be validated, compiled, and attached to
a live Group without inventing a second execution model.
"""

from __future__ import annotations

import json
import logging
import re
import zlib
from typing import Any, Protocol

from flow.compiler import CompileError, compile_strategy
from flow.schemas import BranchSpec, EdgeSpec, LoopLimits, ParamSpec, SlotSpec, StepSpec, StrategySpec

logger = logging.getLogger(__name__)

_RACE_UNIT_TYPE = {
    "terran": "terran/marine",
    "protoss": "protoss/stalker",
    "zerg": "zerg/roach",
}

_TACTICS_PROMPT = """\
You are a StarCraft II tactical script generator. Return ONLY one JSON object, no prose, no code fences.
The JSON must be a valid Flow StrategySpec. Follow this schema exactly:
{
  "manifest_version": 1,
  "id": "short_snake_case",
  "version": 1,
  "race": ["terran"],
  "display_name_zh": "中文名",
  "description_zh": "中文说明",
  "usage_zh": "如何使用",
  "boundaries_zh": "边界条件",
  "group_slots": [{"name": "main", "display_name_zh": "主战部队"}],
  "params": {
    "min_units": {"type": "int", "default": 8, "live_editable": true},
    "target_region": {"type": "region", "default": "enemy_natural", "live_editable": false}
  },
  "variables": {},
  "static_preconditions": [],
  "initial_step": "step_id",
  "steps": [
    {
      "step_id": "step_id",
      "display_name_zh": "步骤名",
      "locals": {},
      "progress": null,
      "branches": [
        {
          "branch_id": "b_id",
          "when": {"op": "group_count", "args": ["main"]},
          "do": [{"op": "exit_strategy", "args": ["failed", "GROUP_EMPTY"]}]
        },
        {
          "branch_id": "b_default",
          "when": null,
          "do": [{"op": "group_action", "kwargs": {"slot": "main", "type": "terran/marine", "action": "move_to", "params": {"target": {"op": "region_center", "args": ["target_region"]}}}}]
        }
      ]
    }
  ],
  "edges": [
    {"from": "step_id", "to": "next_step", "kind": "done", "reason": "ARRIVED"}
  ],
  "on_exit": "release",
  "loop_limits": {"max_step_transitions": 100},
  "tests": []
}

Allowed predicate ops: group_count, arrived, distance_between, group_center_in_region,
group_hp_ratio, engaged, under_attack, damaged_by, enemy_count_near, enemy_visible_in,
has_building, has_ready_base, unit_count, game_time, strategy_elapsed, step_elapsed,
timer_elapsed, event_occurred, user_cancel, group_center, region_center, enemy_center,
distance, param, const, coalesce, and, or, not, ==, !=, <, <=, >, >=.
Value ops may return null when their data is unavailable (region_center without a spatial
model, enemy_center without visible enemies, group_center for an empty group). Wrap a
target in coalesce to declare a fallback, e.g.
{"op": "coalesce", "args": [{"op": "enemy_center"}, {"op": "region_center", "args": ["enemy_base"]}]}.
An action whose target is null produces no command at all.
Allowed action ops: set_local, set_variable, start_timer, stop_timer, exit_step,
exit_strategy, group_action.
Allowed group actions: move_to, attack_move_to, hold_position, follow, focus_fire,
load, unload, use_ability, patrol, stop.
Use the group slot "main" for the main fighting force. Choose race-appropriate unit
type_ref for the requested race (terran/marine, protoss/stalker, zerg/roach, or a more
specific catalog type if relevant). Cover micro-operations when useful: kiting,
focus fire, stutter-step, ability usage, repositioning.

User race: {race}
User tactic description: {description}
"""


class LLMClient(Protocol):
    def complete(self, prompt: str) -> str: ...


def _strategy_id(description: str, race: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", description.lower()).strip("_")[:40]
    crc = zlib.crc32(description.encode("utf-8")) & 0xFFFFFFFF
    return f"custom_{race}_{slug or 'tactic'}_{crc:08x}"


def _race_unit(race: str) -> str:
    return _RACE_UNIT_TYPE.get(race, "terran/marine")


def _template_strategy(description: str, race: str) -> StrategySpec:
    """Deterministic offline fallback: a kiting/stutter-step micro tactic."""
    unit_type = _race_unit(race)
    sid = _strategy_id(description, race)
    destination = {"op": "region_center", "args": [{"op": "param", "args": ["target_region"]}]}
    return StrategySpec(
        manifest_version=1,
        id=sid,
        version=1,
        race=[race],
        display_name_zh="自动生成·走A拉扯",
        description_zh=description or "根据自然语言生成的拉扯/微操战术",
        usage_zh="绑定主战部队后自动执行走A拉扯，接敌后交替攻击与后撤。",
        boundaries_zh="只适用于地面远程单位；需要至少一个主战单位。",
        group_slots=[SlotSpec(name="main", display_name_zh="主战部队")],
        params={
            "min_units": ParamSpec(type="int", default=4, live_editable=True),
            "target_region": ParamSpec(type="region", default="enemy_natural", live_editable=False),
            "attack_every_seconds": ParamSpec(type="float", default=2.0, live_editable=True),
            "engage_radius": ParamSpec(type="float", default=12.0, live_editable=True),
        },
        variables={},
        static_preconditions=[],
        initial_step="formup",
        steps=[
            StepSpec(
                step_id="formup",
                display_name_zh="集结等待",
                branches=[
                    BranchSpec(
                        branch_id="b_empty",
                        when={
                            "op": "==",
                            "args": [{"op": "group_count", "args": ["main"]}, {"op": "const", "args": [0]}],
                        },
                        do=[{"op": "exit_strategy", "args": ["failed", "GROUP_EMPTY"]}],
                    ),
                    BranchSpec(
                        branch_id="b_ready",
                        when={
                            "op": ">=",
                            "args": [
                                {"op": "group_count", "args": ["main"]},
                                {"op": "param", "args": ["min_units"]},
                            ],
                        },
                        do=[
                            {"op": "start_timer", "args": ["attack_timer", 0]},
                            {"op": "exit_step", "args": ["done", "FORMED"]},
                        ],
                    ),
                ],
            ),
            StepSpec(
                step_id="kite",
                display_name_zh="走A拉扯",
                branches=[
                    BranchSpec(
                        branch_id="b_empty",
                        when={
                            "op": "==",
                            "args": [{"op": "group_count", "args": ["main"]}, {"op": "const", "args": [0]}],
                        },
                        do=[{"op": "exit_strategy", "args": ["failed", "GROUP_EMPTY"]}],
                    ),
                    BranchSpec(
                        branch_id="b_clear",
                        when={
                            "op": "and",
                            "args": [
                                {"op": "arrived", "args": ["main", destination, 12]},
                                {
                                    "op": "<=",
                                    "args": [
                                        {
                                            "op": "enemy_count_near",
                                            "args": [
                                                {"op": "group_center", "args": ["main"]},
                                                {"op": "param", "args": ["engage_radius"]},
                                            ],
                                        },
                                        {"op": "const", "args": [0]},
                                    ],
                                },
                            ],
                        },
                        do=[{"op": "exit_step", "args": ["done", "TARGET_CLEAR"]}],
                    ),
                    BranchSpec(
                        branch_id="b_advance",
                        when={
                            "op": "<=",
                            "args": [
                                {
                                    "op": "enemy_count_near",
                                    "args": [
                                        {"op": "group_center", "args": ["main"]},
                                        {"op": "param", "args": ["engage_radius"]},
                                    ],
                                },
                                0,
                            ],
                        },
                        do=[
                            {
                                "op": "group_action",
                                "kwargs": {
                                    "slot": "main",
                                    "type": unit_type,
                                    "action": "attack_move_to",
                                    "params": {"target": destination},
                                },
                            }
                        ],
                    ),
                    BranchSpec(
                        branch_id="b_attack",
                        when={"op": "timer_elapsed", "args": ["attack_timer"]},
                        do=[
                            {
                                "op": "group_action",
                                "kwargs": {
                                    "slot": "main",
                                    "type": unit_type,
                                    "action": "attack_move_to",
                                    "params": {"target": {"op": "enemy_center"}},
                                },
                            },
                            {
                                "op": "start_timer",
                                "args": ["attack_timer", {"op": "param", "args": ["attack_every_seconds"]}],
                            },
                        ],
                    ),
                    BranchSpec(
                        branch_id="b_reposition",
                        when=None,
                        do=[
                            {
                                "op": "group_action",
                                "kwargs": {
                                    "slot": "main",
                                    "type": unit_type,
                                    "action": "move_to",
                                    "params": {"target": {"op": "region_center", "args": ["main_base"]}},
                                },
                            }
                        ],
                    ),
                ],
            ),
            StepSpec(
                step_id="hold",
                display_name_zh="驻守",
                branches=[
                    BranchSpec(
                        branch_id="b_done",
                        when=None,
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            ),
        ],
        edges=[
            EdgeSpec(from_="formup", to="kite", kind="done", reason="FORMED"),
            EdgeSpec(from_="kite", to="hold", kind="done", reason="TARGET_CLEAR"),
        ],
        on_exit="keep_idle",
        loop_limits=LoopLimits(max_step_transitions=100),
        tests=[],
    )


def _parse_llm_strategy(raw: str, race: str) -> StrategySpec:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("LLM tactic output must be a JSON object")
    data.setdefault("race", [race])
    spec = StrategySpec.model_validate(data)
    if race not in spec.race:
        spec.race.append(race)
    # Compile early so invalid scripts are rejected before they reach the live pipeline.
    compile_strategy(spec)
    return spec


_EDIT_PROMPT = """\
You are a StarCraft II tactical script editor. Return ONLY one JSON object, no prose, no code fences.
The JSON must be a modified Flow StrategySpec (same schema as the input). Keep the same strategy id
unless the user explicitly asks for a new one. Apply the requested edit while preserving valid structure:
group_slots, params, steps, branches, edges must remain compilable.

Current strategy JSON:
{existing}

User race: {race}
User edit request: {description}
"""


def _apply_simple_param_edit(spec: StrategySpec, description: str) -> StrategySpec:
    """Deterministic offline fallback for common '把参数改成 N' edits."""
    m = re.search(r"把\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:改成|设为|调整为|调到)\s*(\d+)", description)
    if m and m.group(1) in spec.params:
        spec.params[m.group(1)].default = int(m.group(2))
    return spec


def generate_strategy(
    description: str,
    race: str = "terran",
    llm_client: LLMClient | None = None,
) -> StrategySpec:
    """Generate a StrategySpec from natural language.

    Uses the LLM when available; otherwise returns a deterministic micro tactic.
    """
    if llm_client is not None:
        prompt = _TACTICS_PROMPT.replace("{race}", race).replace("{description}", description)
        try:
            return _parse_llm_strategy(llm_client.complete(prompt), race)
        except Exception:
            # Never fail a user request just because an LLM returned malformed JSON — but the
            # player must be able to tell a template from a model-written tactic (project red
            # line: degrade and warn, never degrade silently).
            logger.warning("LLM tactic generation failed; using the template", exc_info=True)
            return _template_strategy(description, race)
    return _template_strategy(description, race)


def edit_strategy(
    description: str,
    existing: StrategySpec | dict[str, Any],
    race: str = "terran",
    llm_client: LLMClient | None = None,
) -> StrategySpec:
    """Edit an existing StrategySpec from natural language.

    Uses the LLM when available; otherwise applies simple deterministic parameter edits
    and returns the validated strategy unchanged if no edit matched.
    """
    spec = existing if isinstance(existing, StrategySpec) else StrategySpec.model_validate(existing)
    if llm_client is not None:
        prompt = (
            _EDIT_PROMPT.replace("{existing}", spec.model_dump_json())
            .replace("{race}", race)
            .replace("{description}", description)
        )
        try:
            edited = _parse_llm_strategy(llm_client.complete(prompt), race)
            edited.id = spec.id  # Keep stable identity unless LLM was asked for a new one.
            return edited
        except Exception:
            logger.warning("LLM tactic edit failed; falling back to the parameter parser", exc_info=True)
    edited = _apply_simple_param_edit(spec, description)
    errors = validate_strategy(edited)
    if errors:
        # The result used to be thrown away, so a broken edit still answered ok.
        raise ValueError("edited strategy does not compile: " + "; ".join(errors))
    return edited


def validate_strategy(spec: StrategySpec | dict[str, Any]) -> list[str]:
    """Return compile errors for a strategy; empty list means it is executable."""
    if isinstance(spec, dict):
        try:
            validated = StrategySpec.model_validate(spec)
        except Exception as exc:
            return [f"schema: {exc}"]
    else:
        validated = spec
    try:
        compile_strategy(validated)
        return []
    except CompileError as exc:
        return list(exc.errors)
    except Exception as exc:
        return [str(exc)]
