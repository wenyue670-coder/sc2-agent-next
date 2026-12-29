"""Small deterministic fixtures; install at tests/support/repair_fixtures.py."""

from dataclasses import asdict

from game import (
    BuildingInstance,
    GameCatalog,
    GameState,
    GridPos,
    Placement,
    PlayerState,
    Point2,
    RawGameState,
    UnitInstance,
)

CATALOG = GameCatalog.load_all()


def unit(ref="u", type_ref="terran/marine", *, owner=0, x=0.0, hp=45.0, orders=()):
    return UnitInstance(ref, type_ref, owner, Point2(x, 0.0), hp, 45.0, orders=orders)


def building(ref, type_ref, *, owner=0, progress=1.0, queue=()):
    entry = CATALOG.resolve(type_ref)
    return BuildingInstance(
        ref,
        type_ref,
        owner,
        Placement.explicit(GridPos(10, 10), entry.footprint_size or 3),
        100.0,
        100.0,
        progress,
        production={"queue": tuple(queue)},
    )


def state(
    *,
    t=0.0,
    race="terran",
    minerals=1000,
    gas=1000,
    used=10,
    cap=50,
    units=(),
    buildings=(),
    upgrades=(),
):
    return GameState(
        int(t),
        float(t),
        int(t),
        {0: PlayerState(0, race, minerals, gas, used, cap)},
        tuple(units),
        tuple(buildings),
        {},
        tuple(upgrades),
    )


def raw(gs):
    return RawGameState(
        gs.seq,
        gs.game_time,
        gs.tick,
        gs.players,
        gs.units,
        gs.buildings,
        gs.map_layers,
        gs.upgrades,
    )


def runtime_signature(groups, executor):
    pool = groups.pool
    return {
        "free": dict(pool.free),
        "user": dict(pool.user_leased),
        "flow": {gid: dict(us) for gid, us in pool.flow_leased.items()},
        "groups": {gid: asdict(g) for gid, g in groups.groups.items()},
        "strategies": {sid: asdict(s) for sid, s in executor.strategies.items()},
    }
