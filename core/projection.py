"""Projection publishing for the live cockpit (ADR-0036).

Extracted from LivePipeline because that file sits at its size budget: this is the "simulate
what the macro will build next" step, with its own parameters and its own failure mode — a
projection that fails must keep the previous curve and warn, never go silent.
"""

from __future__ import annotations

from typing import Any

from core.serialization import projection_payload
from game import GameCatalog, GameState
from mechanics import get_mechanics
from planner import ProductionModule, ProductionSpec, simulate

# T23: what the projection does and does not simulate, published next to the curve.  The
# cockpit only displays these strings; it never recomputes policy or economy itself.
ASSUMPTIONS_MACRO_DISABLED = ("未添加自动运营新订单；沿用当前快照已有生产。收入、在建建筑与已有队列仍随时间外推。",)
ASSUMPTIONS_MACRO_ENABLED = ("仅按造工/补给/气矿政策推演；未包含完整造兵、科技与扩张计划。",)


def _assumptions(config: Any) -> tuple[str, ...]:
    return ASSUMPTIONS_MACRO_ENABLED if config.macro_enabled else ASSUMPTIONS_MACRO_DISABLED


def _spec(config: Any) -> ProductionSpec:
    """The single live production module the projection models.

    keep_supply makes it model the depot the macro WILL build, so "supply blocked" stops
    being a standing false alarm while the real game sits on spare supply. keep_gas models
    the extractor: without it the projected gas curve is flat zero and every gas-costing
    production reads as "瓦斯不足" forever.

    When automation is off there is no fixed macro policy to project: the spec is empty.
    ``simulate`` still advances the observed world - income, structures under construction
    and existing own production queues - so an empty spec never means a frozen projection.
    """
    if not config.macro_enabled:
        return ProductionSpec(modules=[])
    return ProductionSpec(
        modules=[
            ProductionModule(
                instance_id="live_prod",
                module_ref="live",
                params={
                    "keep_workers": config.worker_target,
                    "keep_supply": 2,
                    "keep_gas": 1,
                },
            )
        ]
    )


def compute_projection(enriched: GameState, catalog: GameCatalog, config: Any) -> dict[str, Any]:
    """Simulate the production curve and assemble the payload the cockpit draws."""
    projected = simulate(
        enriched,
        _spec(config),
        get_mechanics(config.race),
        horizon=config.projection_horizon,
        catalog=catalog,
    )
    return projection_payload(projected, config.projection_horizon, assumptions=_assumptions(config))
