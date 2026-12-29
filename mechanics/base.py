"""Mechanics contracts shared by all races.

``RaceMechanics`` answers race-specific production/build/tech questions.
``LayerComputer`` computes deterministic map layers (power, addon_attachment)
from buildings plus raw dynamic layers (ADR-0001 §5).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping

from game.catalog import CatalogEntry, GameCatalog
from game.coordinates import Placement
from game.requirements import missing_required_refs, ready_owned_type_refs
from game.state import BuildingInstance, GameState, MapLayer, PlayerState

# --- Income model constants (ADR-0036) -------------------------------------------------
# MEASURED on real matches with tools/measure_mechanics.py (AcropolisLE, SC2 Base97579),
# read from SC2's own collected_minerals score so that spending cannot distort the rate:
#
#   terran, 13 workers, 299s window -> 0.915 minerals/worker/second
#   zerg,   21 workers, 226s window -> 0.859 minerals/worker/second
#
# The previous value was 0.7, a community order-of-magnitude figure, and it was low by about
# a quarter at every worker count observed (10-21). 0.9 sits between the two long windows.
# It is still one number standing in for a curve that really does bend - per-worker yield
# falls as patches saturate - which is why it lives in exactly one place, and why ADR-0036
# says the projection answers "roughly when can I afford X", not "how much will I have".
#
# Gas is measured too (tools/measure_gas.py): a refinery is built on the geyser NEAREST our
# town hall, three SCVs are sent in, and SC2's own assigned_harvesters confirms all three
# stayed there - 0.905 vespene/worker/second over a 250s window, income read from
# collected_vespene. An earlier run put the refinery on an arbitrary geyser across the map
# and measured 0.166, which was the walk rather than the harvest; the distance is now
# reported with the result so that mistake cannot repeat silently.
#
# Minerals and gas landing within 1% of each other (0.915 / 0.905) is not a coincidence to
# smooth over - they are independent measurements in the same time base, and agreeing is
# what gives either of them credibility.
#
# Still deliberately not modelled (ADR-0036): patch distance, the saturation curve itself,
# MULE / chrono / inject, interrupted trips, patch depletion.
MINERALS_PER_WORKER_PER_SECOND = 0.9
VESPENE_PER_WORKER_PER_SECOND = 0.9
MINERAL_WORKERS_PER_BASE = 16
VESPENE_WORKERS_PER_GEYSER = 3

# Fallback power radius when a catalog entry provides power without declaring a radius.
# The catalog is authoritative (entry.layers_provided); this exists so a missing declaration
# degrades to a documented number instead of an anonymous 7.0 sitting in the loop body.
DEFAULT_POWER_RADIUS = 6.5


class RaceMechanics(ABC):
    """Race production/build/tech rules."""

    race: str

    @abstractmethod
    def supply_provided(self, type_: CatalogEntry) -> int:
        """How much supply this type provides once built."""

    @abstractmethod
    def can_build(
        self,
        state: GameState,
        catalog: GameCatalog,
        type_id: str,
        placement: Placement | None = None,
    ) -> tuple[bool, list[str]]:
        """Whether a building can be started now (resources/requirements/placement)."""

    @abstractmethod
    def can_train(
        self,
        state: GameState,
        catalog: GameCatalog,
        type_id: str,
        producer: BuildingInstance | None = None,
    ) -> tuple[bool, list[str]]:
        """Whether a unit can be trained now."""

    @abstractmethod
    def build_time(self, type_: CatalogEntry) -> float:
        """Seconds to build/train this type."""

    # --- projection support (ADR-0036) ---------------------------------------------------
    # The projection asks these instead of inlining its own economy/production rules, so a race
    # only has to override what the catalog cannot express.  Defaults here are race-independent.

    def harvest_rates(self) -> tuple[float, float]:
        """(minerals, vespene) gathered per worker per second."""
        return MINERALS_PER_WORKER_PER_SECOND, VESPENE_PER_WORKER_PER_SECOND

    def income_per_second(self, state: GameState, catalog: GameCatalog) -> tuple[float, float]:
        """Deterministic (minerals, vespene) income for player 0.

        Workers are assigned to gas first (up to three per finished gas building) and the rest
        mine minerals (up to sixteen per finished town hall).  No town hall means no mineral
        income: there is nowhere to return the load.
        """
        workers = 0
        for unit in state.units:
            if unit.owner != 0:
                continue
            try:
                entry = catalog.resolve(unit.type_ref)
            except KeyError:
                continue
            if "worker" in entry.roles:
                workers += 1
        bases = 0
        geysers = 0
        for building in state.buildings:
            if building.owner != 0:
                continue
            if building.progress is not None and building.progress < 1.0:
                continue
            try:
                entry = catalog.resolve(building.type_ref)
            except KeyError:
                continue
            if "town_hall" in entry.roles:
                bases += 1
            if "gather_gas" in entry.capabilities:
                geysers += 1
        mineral_rate, vespene_rate = self.harvest_rates()
        gas_miners = min(max(0, workers), geysers * VESPENE_WORKERS_PER_GEYSER)
        mineral_miners = min(max(0, workers - gas_miners), bases * MINERAL_WORKERS_PER_BASE)
        return mineral_miners * mineral_rate, gas_miners * vespene_rate

    def initial_production_resources(self, state: GameState, catalog: GameCatalog) -> dict[str, float]:
        """Race-specific production resources the live game already has.  Default: none.

        Starting a projection from zero when the game actually has some makes it silently
        pessimistic, which is worse than being wrong loudly.
        """
        return {}

    def advance_production_resources(
        self,
        state: GameState,
        catalog: GameCatalog,
        resources: dict[str, float],
        dt: float,
    ) -> None:
        """Advance race-specific production resources (zerg larva).  Default: none exist."""
        return None

    def production_time(self, type_: CatalogEntry, state: GameState, catalog: GameCatalog) -> float:
        """How long one unit of this type takes to come out, in this game state.

        Defaults to build_time. It exists because protoss production is not a property of
        the type alone: once warp gate research is done, the same zealot arrives on a warp
        cooldown instead of a gateway build time.
        """
        return self.build_time(type_)

    def train_blockers(
        self,
        state: GameState,
        catalog: GameCatalog,
        type_: CatalogEntry,
        resources: dict[str, float],
    ) -> list[str]:
        """Extra reasons this unit cannot start now, beyond cost/supply/requirements."""
        return []

    def consume_for_train(self, type_: CatalogEntry, resources: dict[str, float]) -> None:
        """Spend race-specific production resources when training starts.  Default: none."""
        return None

    def units_per_train(self, type_: CatalogEntry) -> int:
        """How many units one completed training order yields (zergling: two)."""
        return 1

    def build_consumes_worker(self) -> bool:
        """True when starting a building consumes a worker (zerg drone morph)."""
        return False

    def model_gaps(self, state: GameState, catalog: GameCatalog) -> list[str]:
        """Named gaps between this model and the real game, given the current state.

        A gap is reported, never guessed around: the projection turns each name into a warning
        so a player sees "this prediction is known to be off" instead of a confident wrong
        number (ADR-0036).
        """
        return []


class GenericRaceMechanics(RaceMechanics):
    """Catalog-driven mechanics usable by any race.

    Every rule here is answered from catalog data (costs / requires / kind / supply), so
    nothing in it is race-specific: it is the shared baseline, and a race only needs its
    own subclass for rules the catalog cannot express (zerg larva economy, protoss warp-in
    timings, ...).  See SCOPE.md for what V1 does and does not model.
    """

    def __init__(self, race: str = "terran") -> None:
        self.race = race

    def supply_provided(self, type_: CatalogEntry) -> int:
        return int(type_.supply_provided or 0)

    def _player(self, state: GameState) -> PlayerState | None:
        # V1 assumes player 0 is self.
        return state.players.get(0)

    def _type_exists(self, state: GameState, type_id: str) -> bool:
        """True only for a completed entity owned by us (shared fact in game.requirements)."""
        return type_id in ready_owned_type_refs(state)

    def _requirements_ok(self, state: GameState, type_: CatalogEntry) -> list[str]:
        return [f"missing requirement {req}" for req in missing_required_refs(state, type_.requires)]

    def can_build(
        self,
        state: GameState,
        catalog: GameCatalog,
        type_id: str,
        placement: Placement | None = None,
    ) -> tuple[bool, list[str]]:
        try:
            entry = catalog.resolve(type_id)
        except KeyError:
            return False, [f"unknown type {type_id}"]
        if entry.kind != "structure" and not entry.is_addon:
            return False, [f"{type_id} is not a building"]
        problems: list[str] = []
        if placement is None:
            problems.append("MISSING_PLACEMENT")
        player = self._player(state)
        if player is not None:
            if player.minerals < entry.costs.get("minerals", 0):
                problems.append("insufficient minerals")
            if player.vespene < entry.costs.get("vespene", 0):
                problems.append("insufficient vespene")
        problems.extend(self._requirements_ok(state, entry))
        return (not problems), problems

    def can_train(
        self,
        state: GameState,
        catalog: GameCatalog,
        type_id: str,
        producer: BuildingInstance | None = None,
    ) -> tuple[bool, list[str]]:
        try:
            entry = catalog.resolve(type_id)
        except KeyError:
            return False, [f"unknown type {type_id}"]
        if entry.kind != "army" and entry.kind != "worker":
            return False, [f"{type_id} is not a trainable unit"]
        problems: list[str] = []
        player = self._player(state)
        if player is not None:
            if player.minerals < entry.costs.get("minerals", 0):
                problems.append("insufficient minerals")
            if player.vespene < entry.costs.get("vespene", 0):
                problems.append("insufficient vespene")
            supply_cost = entry.supply_cost or 0
            if player.supply_used + supply_cost > player.supply_cap:
                problems.append("supply blocked")
        problems.extend(self._requirements_ok(state, entry))
        if producer is not None:
            if producer.owner != 0:
                problems.append(f"producer {producer.type_ref} is not owned by us")
            if producer.progress is not None and producer.progress < 1.0:
                problems.append(f"producer {producer.type_ref} is not complete")
            if entry.produced_by and producer.type_ref not in entry.produced_by:
                problems.append(f"{producer.type_ref} cannot train {type_id}")
        return (not problems), problems

    def build_time(self, type_: CatalogEntry) -> float:
        return type_.build_time or 0.0


class LayerComputer:
    """Deterministic map-layer computation (ADR-0001).

    The same function is used online (runtime.world) and offline (import tools),
    so online/offline results are identical.
    """

    def __init__(self, catalog: GameCatalog):
        self.catalog = catalog

    def compute(
        self,
        buildings: Iterable[BuildingInstance],
        dynamic: Mapping[str, MapLayer] | None = None,
        width: int = 0,
        height: int = 0,
    ) -> dict[str, MapLayer]:
        dynamic = dynamic or {}
        # Infer dimensions from dynamic layers if not supplied.
        if width <= 0 or height <= 0:
            for layer in dynamic.values():
                width = max(width, layer.width)
                height = max(height, layer.height)
        if width <= 0 or height <= 0:
            return {}

        # Mutable grids first, frozen MapLayers once at the end.  The old version rebuilt the
        # whole immutable grid for EVERY marked cell (object.__setattr__ per cell), which is
        # thousands of tuple rebuilds per pylon per frame - inside the frame lock.
        power_cells = [[0] * width for _ in range(height)]
        addon_cells = [[0] * width for _ in range(height)]

        for b in buildings:
            try:
                entry = self.catalog.resolve(b.type_ref)
            except KeyError:
                continue
            if b.placement is None or not b.placement.resolved:
                continue
            assert b.placement.tl is not None and b.placement.br is not None
            tl = b.placement.tl
            br = b.placement.br
            # The catalog names this capability "provide_power" (pylon); asking for "power"
            # matched nothing, so this layer was silently all zeros for every race (005 U9).
            if "provide_power" in entry.capabilities or "power" in entry.capabilities:
                radius = self.power_radius(entry)
                # A power field is a CIRCLE around the source.  Chebyshev distance made it a
                # square, so corners were reported as powered when the game says they are not.
                center_x = (tl.x + br.x) / 2.0
                center_y = (tl.y + br.y) / 2.0
                radius_sq = radius * radius
                for y in range(max(0, int(center_y - radius)), min(height - 1, int(center_y + radius) + 1) + 1):
                    dy = y - center_y
                    for x in range(max(0, int(center_x - radius)), min(width - 1, int(center_x + radius) + 1) + 1):
                        dx = x - center_x
                        if dx * dx + dy * dy <= radius_sq:
                            power_cells[y][x] = 1
            if entry.kind == "addon":
                for y in range(max(0, tl.y), min(height - 1, br.y) + 1):
                    for x in (tl.x - 1, br.x + 1):
                        if 0 <= x < width:
                            addon_cells[y][x] = 1

        def frozen(layer_id: str, cells: list[list[int]]) -> MapLayer:
            return MapLayer(
                layer_id=layer_id,
                width=width,
                height=height,
                cells=tuple(tuple(row) for row in cells),
                default=0,
            )

        result = dict(dynamic)
        result["power"] = frozen("power", power_cells)
        result["addon_attachment"] = frozen("addon_attachment", addon_cells)
        return result

    def power_radius(self, entry: CatalogEntry) -> float:
        """Power radius for a source, from the catalog when it says so.

        The radius belongs in the catalog (`layers_provided`), not in this loop: a wrong field
        size is then one data edit away instead of a code change.
        """
        for provided in entry.layers_provided:
            if provided.layer_id == "power" and provided.radius is not None:
                return float(provided.radius)
        return DEFAULT_POWER_RADIUS
