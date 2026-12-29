"""convert_bot_state tests using fake burnysc2-like objects (no SC2 needed)."""

from __future__ import annotations

import json

import pytest

from driver.real_game_port import RealSc2GamePort
from driver.sc2_mapping import convert_bot_state
from game import GameCatalog
from view.state_payload import raw_state_to_payload


class _FakeTypeId:
    def __init__(self, name: str):
        self.name = name


class _FakeUnit:
    def __init__(self, tag: int, type_name: str, pos, mine: bool = True):
        self.tag = tag
        self.type_id = _FakeTypeId(type_name)
        self.is_mine = mine
        self.position = type("P", (), {"x": pos[0], "y": pos[1]})()
        self.health = 45.0
        self.health_max = 45.0
        self.build_progress = 1.0
        self.footprint_radius: float | None = None
        self.radius = 1.0
        self.orders: list = []


class _FakeStructure(_FakeUnit):
    def __init__(self, tag: int, type_name: str, pos, mine: bool = True):
        super().__init__(tag, type_name, pos, mine)
        self.footprint_radius = 2.5
        self.build_progress = 0.5


class _FakeNDArray:
    def __init__(self, height: int, width: int):
        self._data = [[0] * width for _ in range(height)]

    def tolist(self) -> list[list[int]]:
        return self._data


class _FakePixelMap:
    def __init__(self, width=10, height=10):
        self.width = width
        self.height = height
        self.data_numpy = _FakeNDArray(height, width)


class _FakeState:
    game_loop = 100
    creep = _FakePixelMap()
    visibility = _FakePixelMap()


class _FakeBot:
    race = type("R", (), {"name": "Terran"})()
    minerals = 100
    vespene = 50
    supply_used = 8
    supply_cap = 13
    state = _FakeState()
    units = [_FakeUnit(1, "MARINE", (10.0, 20.0))]
    enemy_units = [_FakeUnit(3, "ZERGLING", (50.0, 50.0), mine=False)]
    structures = [_FakeStructure(2, "COMMANDCENTER", (40.0, 30.0))]

    @property
    def time(self) -> float:
        return 4.46


def test_convert_bot_state() -> None:
    raw = convert_bot_state(_FakeBot(), GameCatalog.load_all())
    assert raw.seq == 100
    assert raw.players[0].race == "terran"
    assert raw.players[0].minerals == 100
    assert len(raw.units) == 2
    assert any(u.owner == 1 and u.type_ref == "zerg/zergling" for u in raw.units)
    assert len(raw.buildings) == 1
    assert raw.buildings[0].type_ref == "terran/command_center"
    assert raw.map_layers["creep"].width == 10


def test_real_port_race_param() -> None:
    port = RealSc2GamePort(race="zerg")
    assert port.race == "zerg"


def test_real_port_defaults_to_normal_play_not_test() -> None:
    port = RealSc2GamePort()
    assert port.realtime is True
    assert port.game_time_limit is None


def test_morph_ability_mapping_names_exist() -> None:
    # burnysc2 lives in the optional [driver] extra: skip instead of erroring when the
    # gate runs without it (CI installs the extra, so the check does run there).
    pytest.importorskip("sc2", reason="burnysc2 (optional [driver] extra) is not installed")
    from sc2.ids.ability_id import AbilityId

    from driver.real_game_port import _MORPH_ABILITY_BY_TYPE

    assert "zerg/baneling" in _MORPH_ABILITY_BY_TYPE
    for ability_name in _MORPH_ABILITY_BY_TYPE.values():
        assert hasattr(AbilityId, ability_name), f"missing AbilityId.{ability_name}"


def test_raw_state_to_payload_is_json_serializable() -> None:
    raw = convert_bot_state(_FakeBot(), GameCatalog.load_all())
    payload = raw_state_to_payload(raw)
    text = json.dumps(payload, ensure_ascii=False)
    assert '"seq": 100' in text or '"seq":100' in text
    assert payload["running"] is True
    assert payload["buildings"][0]["type_ref"] == "terran/command_center"


class _FakeAbility:
    def __init__(self, name: str):
        self.id = f"AbilityId.{name}"


class _FakeOrder:
    def __init__(self, ability_name: str, target=None):
        self.ability = _FakeAbility(ability_name)
        self.target = target


class _FakePoint:
    def __init__(self, x: float, y: float):
        self.x = x
        self.y = y


class _FakeOrderedBot(_FakeBot):
    """Own unit with a point-targeted order and an enemy with a tag-targeted order."""

    def __init__(self) -> None:
        own = _FakeUnit(1, "MARINE", (10.0, 20.0))
        own.orders = [_FakeOrder("MOVE", _FakePoint(41.5, 129.5))]
        enemy = _FakeUnit(3, "ZERGLING", (50.0, 50.0), mine=False)
        enemy.orders = [_FakeOrder("ATTACK", 4321)]
        idle = _FakeUnit(4, "SCV", (11.0, 21.0))
        idle.orders = [_FakeOrder("HOLDPOSITION")]
        self.units = [own, idle]
        self.enemy_units = [enemy]
        self.structures = []


def test_orders_carry_a_structured_target() -> None:
    """004 phase 2: verification needs the coordinates, not str(order.target)."""
    raw = convert_bot_state(_FakeOrderedBot(), GameCatalog.load_all())
    own = next(u for u in raw.units if u.unit_ref == "1")
    enemy = next(u for u in raw.units if u.unit_ref == "3")
    idle = next(u for u in raw.units if u.unit_ref == "4")

    assert own.orders[0]["ability"] == "MOVE"
    assert own.orders[0]["target_point"] == {"x": 41.5, "y": 129.5}
    assert own.orders[0]["target_tag"] is None

    assert enemy.orders[0]["ability"] == "ATTACK"
    assert enemy.orders[0]["target_tag"] == 4321
    assert enemy.orders[0]["target_point"] is None

    assert idle.orders[0]["target_point"] is None
    assert idle.orders[0]["target_tag"] is None
    assert idle.orders[0]["target"] is None


def test_orders_stay_json_serializable() -> None:
    payload = raw_state_to_payload(convert_bot_state(_FakeOrderedBot(), GameCatalog.load_all()))
    json.dumps(payload, ensure_ascii=False)


def test_observed_mineral_tag_roundtrips_into_driver_gather_target():
    import queue

    from driver import CommandPolicy
    from driver.real_game_port import _make_driver_bot

    class MineralBot(_FakeBot):
        mineral_field = [_FakeUnit(91, "MINERALFIELD", (41.0, 32.0), mine=False)]

    catalog = GameCatalog.load_all()
    raw = convert_bot_state(MineralBot(), catalog)
    patch = next(u for u in raw.units if u.unit_ref == "91")
    assert patch.owner == -1 and patch.type_ref == "neutral/mineral_field"
    assert (patch.pos.x, patch.pos.y) == (41.0, 32.0)
    bot = _make_driver_bot(None, queue.Queue(), catalog, CommandPolicy.load())
    bot.units = []
    bot.structures = []
    bot.mineral_field = MineralBot.mineral_field
    assert bot._target_unit(patch.unit_ref) is MineralBot.mineral_field[0]


def test_visible_enemy_structures_are_available_for_combat_target_context():
    class EnemyBaseBot(_FakeBot):
        enemy_structures = [_FakeStructure(88, "HATCHERY", (50.0, 50.0), mine=False)]

    raw = convert_bot_state(EnemyBaseBot(), GameCatalog.load_all())
    enemy = next(b for b in raw.buildings if b.building_ref == "88")
    assert enemy.owner == 1 and enemy.type_ref == "zerg/hatchery"
    assert enemy.placement.center is not None


def test_fog_building_placeholder_is_not_a_current_health_observation():
    ghost = _FakeStructure(90, "HATCHERY", (50.0, 50.0), mine=False)
    ghost.health_max = 0

    class FogBot(_FakeBot):
        enemy_structures = [ghost]

    raw = convert_bot_state(FogBot(), GameCatalog.load_all())
    assert all(b.building_ref != "90" for b in raw.buildings)
    assert raw.buildings and raw.players[0].minerals == 100


def test_native_weapon_observations_and_shields_survive_payload():
    class WeaponBot(_FakeBot):
        enemy_structures: list[_FakeStructure]

    bot = WeaponBot()

    class WeaponData:
        ground_dps: float = 10.0
        ground_range: float = 5.0
        air_dps: float = 10.0
        air_range: float = 5.0
        shield: float = 0.0
        is_flying: bool = False

    class ArmedUnit(WeaponData, _FakeUnit):
        pass

    class ArmedStructure(WeaponData, _FakeStructure):
        pass

    marine = ArmedUnit(10, "MARINE", (5, 5))
    marine.ground_dps, marine.ground_range = 10.0, 5.0
    marine.air_dps, marine.air_range = 10.0, 5.0
    marine.shield, marine.is_flying = 12.0, False
    enemy = ArmedStructure(20, "SPINECRAWLER", (8, 8), mine=False)
    enemy.ground_dps, enemy.ground_range = 20.0, 7.0
    enemy.air_dps, enemy.air_range = 0.0, 0.0
    bot.units, bot.enemy_units, bot.structures = [marine], [], []
    bot.enemy_structures = [enemy]
    raw = convert_bot_state(bot, GameCatalog.load_all())
    assert raw.units[0].combat is not None and raw.units[0].combat.shields == 12.0
    assert raw.buildings[0].combat is not None and raw.buildings[0].combat.ground_range == 7.0
    payload = raw_state_to_payload(raw)
    assert payload["units"][0]["combat"]["ground_dps"] == 10
    assert payload["buildings"][0]["combat"]["ground_dps"] == 20
    assert "shields" in json.dumps(payload)


def test_missing_weapon_observations_remain_unknown():
    raw = convert_bot_state(_FakeBot(), GameCatalog.load_all())
    assert all(u.combat is None for u in raw.units)
    assert "combat" not in raw_state_to_payload(raw)["units"][0]
