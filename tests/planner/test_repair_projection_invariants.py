"""T30: projection property tests around supply caps.

Both properties run small fixed-seed simulations over legal own production only:
- starting under/at cap, new training must never push ``supply_used`` over ``supply_cap``;
- starting over cap is a legal observed state: it may persist, but must not be silently
  clamped down to the cap (that would hide a real supply block).
"""

from __future__ import annotations

import random

from mechanics import get_mechanics
from planner import ProductionModule, ProductionSpec, simulate
from tests.support.repair_fixtures import CATALOG, building, state, unit

HORIZON_MAX = 12


def _projection_case(rng: random.Random, *, over_cap: bool) -> tuple:
    cap = rng.randint(0, 20)
    used = cap + rng.randint(1, 5) if over_cap else rng.randint(0, cap)
    workers = rng.randint(1, 3)
    game_state = state(
        minerals=rng.randint(400, 900),
        gas=0,
        used=used,
        cap=cap,
        units=[unit(f"w{index}", "terran/scv", x=float(index)) for index in range(workers)],
        buildings=[
            building("cc", "terran/command_center"),
            building("bar", "terran/barracks"),
        ],
    )
    spec = ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="invariant",
                module_ref="invariant",
                params={"keep_workers": rng.randint(4, 8), "keep_supply": rng.randint(0, 2)},
            )
        ]
    )
    return game_state, spec, rng.randint(4, HORIZON_MAX)


def test_projection_never_exceeds_cap_when_starting_under_it() -> None:
    trained_frames = 0
    for seed in (2, 8, 21):
        rng = random.Random(seed)
        for _ in range(3):
            game_state, spec, horizon = _projection_case(rng, over_cap=False)
            initial_used = game_state.players[0].supply_used
            projection = simulate(game_state, spec, get_mechanics("terran"), horizon=horizon, catalog=CATALOG)
            for projected in projection.states:
                player = projected.players[0]
                assert player.supply_used <= player.supply_cap, (
                    f"training pushed supply over the cap: {player.supply_used}/{player.supply_cap}"
                )
                assert player.supply_used >= initial_used, "projected supply must not decrease without unit loss"
            trained_frames += sum(
                1 for projected in projection.states if projected.players[0].supply_used > initial_used
            )
    assert trained_frames > 0, "the generated scenarios must actually train at least one unit"


def test_projection_preserves_an_already_over_cap_observation() -> None:
    kept_over_cap = 0
    for seed in (4, 12, 26):
        rng = random.Random(seed)
        for _ in range(3):
            game_state, spec, horizon = _projection_case(rng, over_cap=True)
            initial_used = game_state.players[0].supply_used
            initial_cap = game_state.players[0].supply_cap
            assert initial_used > initial_cap
            projection = simulate(game_state, spec, get_mechanics("terran"), horizon=horizon, catalog=CATALOG)
            assert projection.states[0].players[0].supply_used == initial_used
            for projected in projection.states:
                player = projected.players[0]
                assert player.supply_used >= initial_used, "over-cap supply was silently reduced"
            if any(
                projected.players[0].supply_used > projected.players[0].supply_cap for projected in projection.states
            ):
                kept_over_cap += 1
    assert kept_over_cap > 0, "an initially over-cap state must not be clamped to the cap"
