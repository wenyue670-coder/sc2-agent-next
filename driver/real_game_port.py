"""Real burnysc2 GamePort adapter (M8).

This module is import-safe without burnysc2: the SC2 package is imported lazily
inside methods.  Use :func:`probe_environment` to diagnose the host before
calling ``start``.

Once started, a background thread runs a local game vs Computer and pushes
``RawGameState`` to the configured sink on every ``on_step``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import queue
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from game.catalog import GameCatalog
from game.events import ApplyResult, GameEvent, Intent
from game.state import RawGameState

from .barracks_placement import BarracksPlacementGuard
from .builder_observation import with_builder_flags
from .command_policy import CommandPolicy
from .depot_placement import DepotPlacementGuard
from .environment import find_sc2_path, probe_environment, resolve_auto_map
from .game_port import Sc2GamePort
from .sc2_mapping import convert_bot_state, resolve_command

logger = logging.getLogger(__name__)

# Keep the tail of apply failures: enough to diagnose, bounded so a long game cannot
# grow it without limit.
_MAX_APPLY_ERRORS = 200
# Driver event buffer bound (ADR-0035): far more than one frame can produce.
_MAX_DRIVER_EVENTS = 500
# Attribution fallback: when no order targets the victim, the nearest hostile within this
# distance is the best available guess (ADR-0035 documents this as a heuristic).
_ATTACKER_PROXIMITY_RADIUS = 8.0

_GAS_BUILDINGS = {"terran/refinery", "protoss/assimilator", "zerg/extractor"}


def _remember_unit_tag(memory: dict[int, tuple[int, str | None]], tag: int, owner: int, type_ref: str | None) -> None:
    """Remember what a tag was, so on_unit_destroyed can still report it (ADR-0035)."""
    if tag and type_ref:
        memory[tag] = (owner, type_ref)


def _forget_unit_tag(memory: dict[int, tuple[int, str | None]], tag: int) -> tuple[int, str | None]:
    """Forget a dead tag: without this the map grew for a whole match (006 P1-4)."""
    return memory.pop(tag, (1, None))


def _zerg_larva(units: Sequence[Any]) -> Any | None:
    """The larva a zerg train order must use, or None when there is none (006 P1-8)."""
    return next((u for u in units if getattr(getattr(u, "type_id", None), "name", "") == "LARVA"), None)


async def drain_intents(
    pending: queue.Queue[Intent],
    apply: Callable[[Intent], Awaitable[None]],
    report_error: Callable[[Intent, str], None],
) -> None:
    """Apply every queued intent, reporting each failure and continuing (A5).

    Before this, one raising intent escaped the drain loop into the frame-level
    `except Exception`: the rest of the batch was dropped AND the failure never reached
    `last_apply_errors`.  The player saw one click do nothing, with no explanation.
    """
    while True:
        try:
            intent = pending.get_nowait()
        except queue.Empty:
            return
        try:
            await apply(intent)
        except Exception as exc:  # noqa: BLE001 - one bad intent must not drop the batch
            report_error(intent, f"{type(exc).__name__}: {exc}")


def _point(target: Any) -> Any:
    """Convert an intent target to a burnysc2 Point2, or raise ValueError.

    Returning the raw value used to forward e.g. an unresolved tag string into burnysc2,
    where the resulting exception was swallowed by the frame-level handler (A5).
    """
    from sc2.position import Point2 as Sc2Point2

    if isinstance(target, Sc2Point2):
        return target
    if isinstance(target, tuple | list) and len(target) >= 2:
        return Sc2Point2((float(target[0]), float(target[1])))
    if hasattr(target, "x") and hasattr(target, "y"):
        return Sc2Point2((float(target.x), float(target.y)))
    raise ValueError(f"intent target is not a point or tag: {target!r}")


def _resolve_race(name: str) -> Any:
    """Race lookup with a readable error instead of a bare KeyError (006 P1-8)."""
    from sc2.data import Race

    try:
        return Race[name.capitalize()]
    except KeyError:
        raise ValueError(f"unknown race {name!r}") from None


_MORPH_ABILITY_BY_TYPE = {
    # 权威来源是 burnysc2 的 TRAIN_INFO：ZERGLING -> BANELING 用 MORPHTOBANELING_BANELING。
    # 我一度改成 MORPHZERGLINGTOBANELING_BANELING（也存在），两次真机都没变出毒爆虫——
    # 说明问题不在能力名上，先按权威表放回来，再去查真正的原因。
    "zerg/baneling": "MORPHTOBANELING_BANELING",
    "zerg/overseer": "MORPH_OVERSEER",
    "zerg/lurker": "MORPH_LURKER",
    "zerg/ravager": "MORPHTORAVAGER_RAVAGER",
    "terran/orbital_command": "UPGRADETOORBITAL_ORBITALCOMMAND",
    # 建筑升级用 UPGRADETO*，不是 MORPHTO*。catalog 里写的 MORPHTO_LAIR 和代码里的
    # 兜底 MORPHTOLAIR_LAIR 都不存在：真机上 "造飞龙" 因此卡在巢穴这一步，
    # apply_errors 里刷了 200 条 KeyError: 'MORPHTOLAIR_LAIR'。
    "protoss/archon": "MORPH_ARCHON",
    "zerg/brood_lord": "MORPHTOBROODLORD_BROODLORD",
    "zerg/lair": "UPGRADETOLAIR_LAIR",
    "zerg/hive": "UPGRADETOHIVE_HIVE",
    "zerg/greater_spire": "UPGRADETOGREATERSPIRE_GREATERSPIRE",
}


# 环境探测已搬到 driver/environment.py；这里保留内部别名，本模块与 tools 仍按旧名引用。
_find_sc2_path = find_sc2_path


def _make_driver_bot(
    sink,
    command_queue,
    catalog,
    policy,
    debug_spawn_units=None,
    geometry_callback=None,
    debug_cheats=None,
    step_delay: float = 0.04,
    apply_error_callback=None,
    event_callback=None,
    type_ref_fn=None,
):
    """Create a BotAI subclass without importing burnysc2 at module import time."""
    from sc2.bot_ai import BotAI

    class DriverBot(BotAI):
        def __init__(self):
            self.sink = sink
            self.command_queue = command_queue
            self.catalog = catalog
            self.policy = policy
            self.debug_spawn_units = debug_spawn_units or []
            self.debug_cheats = debug_cheats or []
            self.geometry_callback = geometry_callback
            self.apply_error_callback = apply_error_callback
            self.event_callback = event_callback
            self.type_ref_fn = type_ref_fn
            self.step_delay = step_delay
            self._pending_geyser_items: list[tuple[str, int, int]] = []
            self._delayed_spawn_items: list[tuple[str, int, int, float]] = []
            # Last-known (tag -> (owner, type_ref)) so on_unit_destroyed(tag) - which only
            # receives a tag - can still report what died (ADR-0035).
            self._known_by_tag: dict[int, tuple[int, str | None]] = {}
            self._depot_placement = DepotPlacementGuard()
            self._barracks_placement = BarracksPlacementGuard()

        def _report_event(self, kind: str, payload: dict[str, Any]) -> None:
            if self.event_callback is None:
                return
            self.event_callback(
                {"kind": kind, "payload": payload, "game_time": float(getattr(self, "time", 0.0) or 0.0)}
            )

        def _attacker_type_ref(self, victim: Any) -> str | None:
            """Heuristic attribution, two steps (ADR-0035):

            1. an enemy whose current order targets the victim's tag;
            2. otherwise the nearest enemy within proximity radius - melee attackers stand
               right on their victim, and projectile/splash may clear the order target.

            burnysc2's on_unit_took_damage does not report an attacker at all, so both steps
            are heuristics and may miss (e.g. long-range fire on an unseen unit).
            """
            victim_tag = int(getattr(victim, "tag", 0))
            for enemy in getattr(self, "enemy_units", []):
                for order in getattr(enemy, "orders", []):
                    target = getattr(order, "target", None)
                    if isinstance(target, int) and target == victim_tag:
                        type_ref = self.type_ref_fn(enemy) if self.type_ref_fn else None
                        if type_ref:
                            return type_ref
            victim_pos = getattr(victim, "position", None)
            if victim_pos is None:
                return None
            nearest: Any = None
            nearest_dist = _ATTACKER_PROXIMITY_RADIUS
            for enemy in getattr(self, "enemy_units", []):
                pos = getattr(enemy, "position", None)
                if pos is None:
                    continue
                dist = float(victim_pos.distance_to(pos)) if hasattr(victim_pos, "distance_to") else None
                if dist is None:
                    continue
                if dist <= nearest_dist:
                    nearest = enemy
                    nearest_dist = dist
            if nearest is None:
                return None
            return self.type_ref_fn(nearest) if self.type_ref_fn else None

        async def on_unit_took_damage(self, unit: Any, amount_damage_taken: float) -> None:
            tag = int(getattr(unit, "tag", 0))
            owner = 0 if getattr(unit, "is_mine", False) else 1
            type_ref = self.type_ref_fn(unit) if self.type_ref_fn else None
            _remember_unit_tag(self._known_by_tag, tag, owner, type_ref)
            self._report_event(
                "unit_took_damage",
                {
                    "unit_ref": str(tag),
                    "owner": owner,
                    "type_ref": type_ref,
                    "amount": float(amount_damage_taken),
                    "attacker_type_ref": self._attacker_type_ref(unit),
                },
            )

        async def on_unit_destroyed(self, unit_tag: int) -> None:
            tag = int(unit_tag)
            owner, type_ref = _forget_unit_tag(self._known_by_tag, tag)
            self._report_event("unit_died", {"unit_ref": str(tag), "owner": owner, "type_ref": type_ref})

        async def on_enemy_unit_entered_vision(self, unit: Any) -> None:
            tag = int(getattr(unit, "tag", 0))
            type_ref = self.type_ref_fn(unit) if self.type_ref_fn else None
            _remember_unit_tag(self._known_by_tag, tag, 1, type_ref)
            self._report_event("enemy_entered_vision", {"unit_ref": str(tag), "type_ref": type_ref})

        def _report_apply_error(self, intent: Intent, reason: str) -> None:
            """An intent that changed nothing must be visible, not silently 'ok'."""
            if self.apply_error_callback is None:
                return
            self.apply_error_callback(
                {
                    "intent_id": getattr(intent, "intent_id", None),
                    "kind": getattr(intent, "kind", None),
                    "type_ref": getattr(intent, "type_ref", None),
                    "unit_refs": list(getattr(intent, "unit_refs", ()) or ()),
                    "reason": reason,
                    "game_time": float(getattr(self, "time", 0.0) or 0.0),
                }
            )

        def _report_action_error(self, error: Any) -> None:
            """把 SC2 自己刷在屏幕上的红字接进 apply_errors。

            此前它只有坐在屏幕前的人看得见：我们这边"命令已提交、没有异常"，
            游戏里却什么也没发生。玩家看到"供给不足/需要某建筑"，日志里一片空白。
            """
            context = self._barracks_placement.native_error(error, float(getattr(self, "time", 0.0) or 0.0))
            if self.apply_error_callback is None:
                return
            result = getattr(error, "result", None)
            ability = getattr(error, "ability_id", None)
            self.apply_error_callback(
                {
                    "intent_id": None,
                    "kind": "sc2_action_error",
                    **context,
                    **self._depot_placement.native_error(error, float(getattr(self, "time", 0.0) or 0.0)),
                    "type_ref": None,
                    "unit_refs": [str(getattr(error, "unit_tag", "") or "")],
                    "reason": (
                        f"SC2 拒绝执行 {getattr(ability, 'name', None) or ability}："
                        f"{getattr(result, 'name', None) or result}"
                    ),
                    "game_time": float(getattr(self, "time", 0.0) or 0.0),
                }
            )

        async def on_step(self, iteration: int) -> None:
            try:
                for action_error in getattr(getattr(self, "state", None), "action_errors", ()) or ():
                    self._report_action_error(action_error)
                if iteration == 0:
                    if self.debug_spawn_units:
                        await self._spawn_debug_units()
                    if self.debug_cheats:
                        await self._apply_debug_cheats()
                    self._capture_map_geometry()
                await self._spawn_pending_geyser_units()
                await self._spawn_due_units()
                # Record tags before death callbacks fire, so on_unit_destroyed(tag) can
                # report what died even though the unit object no longer exists.
                if self.event_callback is not None:
                    for group in (getattr(self, "units", []), getattr(self, "enemy_units", [])):
                        for unit in group:
                            tag = int(getattr(unit, "tag", 0))
                            owner = 0 if getattr(unit, "is_mine", False) else 1
                            type_ref = self.type_ref_fn(unit) if self.type_ref_fn else None
                            _remember_unit_tag(self._known_by_tag, tag, owner, type_ref)
                raw = with_builder_flags(self, convert_bot_state(self, self.catalog))
                if self.sink is not None:
                    self.sink(raw)

                await drain_intents(self.command_queue, self._apply_intent, self._report_apply_error)

                # Throttle non-realtime mode so the game is playable instead of
                # running at maximum speed. Commands still work in non-realtime.
                await asyncio.sleep(self.step_delay)
            except Exception as exc:  # never let a pipeline bug kill the game
                logger.exception("on_step failed, game continues: %s", exc)

        def _capture_map_geometry(self) -> None:
            if self.geometry_callback is None:
                return
            from .live_geometry import live_geometry

            self.geometry_callback(live_geometry(self))

        async def _spawn_debug_units(self) -> None:
            from sc2.ids.unit_typeid import UnitTypeId

            commands = []
            geyser_items: list[tuple[str, int, int]] = []
            geysers = list(getattr(self, "vespene_geyser", []))
            for item in self.debug_spawn_units:
                type_ref = item[0]
                count = item[1]
                owner = item[2] if len(item) > 2 else 1
                position = self.start_location
                if len(item) > 3 and item[3] == "geyser":
                    if not geysers:
                        geyser_items.append((type_ref, count, owner))
                        continue
                    position = geysers[0].position
                elif len(item) > 3 and isinstance(item[3], (int, float)):
                    # Delayed spawn: scenarios that need "hostiles ARRIVE later" (e.g. to
                    # observe an engagement transition) cannot use an iteration-0 spawn,
                    # because then contact already exists on the first observed frame.
                    self._delayed_spawn_items.append((type_ref, count, owner, float(item[3])))
                    continue
                entry = self.catalog.resolve(type_ref)
                commands.append((UnitTypeId[entry.sc2_name], count, position, owner))
            if geyser_items:
                self._pending_geyser_items = geyser_items
            if commands:
                await self._client.debug_create_unit(commands)

        async def _spawn_due_units(self) -> None:
            if not self._delayed_spawn_items:
                return
            now = float(getattr(self, "time", 0.0) or 0.0)
            due = [item for item in self._delayed_spawn_items if now >= item[3]]
            if not due:
                return
            self._delayed_spawn_items = [item for item in self._delayed_spawn_items if now < item[3]]
            from sc2.ids.unit_typeid import UnitTypeId

            commands = []
            for type_ref, count, owner, _delay in due:
                entry = self.catalog.resolve(type_ref)
                commands.append((UnitTypeId[entry.sc2_name], count, self.start_location, owner))
            if commands:
                logger.info("debug spawn at t=%.1fs: %s", now, [(c[0].name, c[1], c[3]) for c in commands])
                await self._client.debug_create_unit(commands)

        async def _spawn_pending_geyser_units(self) -> None:
            if not self._pending_geyser_items:
                return
            geysers = list(getattr(self, "vespene_geyser", []))
            if not geysers:
                return
            from sc2.ids.unit_typeid import UnitTypeId

            commands = []
            for type_ref, count, owner in self._pending_geyser_items:
                entry = self.catalog.resolve(type_ref)
                commands.append((UnitTypeId[entry.sc2_name], count, geysers[0].position, owner))
            self._pending_geyser_items = []
            await self._client.debug_create_unit(commands)

        async def _apply_debug_cheats(self) -> None:
            for cheat in self.debug_cheats:
                if cheat == "all_resources":
                    await self._client.debug_all_resources()
                elif cheat == "fast_build":
                    await self._client.debug_fast_build()
                elif cheat == "free":
                    await self._client.debug_free()
                elif cheat == "food":
                    await self._client.debug_food()
                elif cheat == "tech_tree":
                    await self._client.debug_tech_tree()

        async def _apply_intent(self, intent: Intent) -> None:
            try:
                resolved = resolve_command(self.policy, intent)
            except ValueError as exc:
                self._report_apply_error(intent, f"command policy rejected: {exc}")
                return
            tags = {int(t) for t in intent.unit_refs if str(t).isdigit()}
            units = [u for u in list(self.units) + list(self.structures) if u.tag in tags]
            if not units:
                self._report_apply_error(
                    intent,
                    "no own unit matched unit_refs (dead, not ours, or never selected)",
                )
                return
            action = intent.kind
            target = intent.target
            for unit in units:
                if action == "move" and target is not None:
                    self.do(unit.move(_point(target)))
                elif action == "attack" and target is not None:
                    target_unit = self._target_unit(target) if isinstance(target, str) else None
                    self.do(unit.attack(target_unit if target_unit is not None else _point(target)))
                elif action == "hold_position":
                    self.do(unit.hold_position())
                elif action == "patrol" and target is not None:
                    self.do(unit.patrol(_point(target)))
                elif action == "focus_fire" and target is not None:
                    target_unit = self._target_unit(target) if isinstance(target, str) else None
                    if intent.params.get("require_enemy") and (
                        target_unit is None or not target_unit.is_enemy or not target_unit.is_visible
                    ):
                        self._report_apply_error(intent, "focus target is no longer a visible enemy")
                        return
                    self.do(unit.attack(target_unit if target_unit is not None else _point(target)))
                elif action == "stop":
                    self.do(unit.stop())
                elif action == "follow" and target is not None:
                    target_unit = self._target_unit(target)
                    if target_unit is not None:
                        self.do(unit.move(target_unit.position))
                elif action == "load" and target is not None:
                    target_unit = self._target_unit(target)
                    if target_unit is not None:
                        from sc2.ids.ability_id import AbilityId

                        self.do(unit(AbilityId.LOAD_MEDIVAC, target_unit))
                elif action == "unload":
                    from sc2.ids.ability_id import AbilityId

                    if target is not None and hasattr(target, "x"):
                        self.do(unit(AbilityId.UNLOADALLAT, _point(target)))
                    else:
                        self.do(unit(AbilityId.UNLOADALL))
                elif action == "cancel":
                    self._cancel_unit(unit, intent)
                elif action == "use_ability":
                    self._use_ability(unit, resolved["ability"], intent, target)
                elif action == "train" and intent.type_ref is not None:
                    try:
                        if intent.type_ref.startswith("zerg/"):
                            entry = catalog.resolve(intent.type_ref)
                            larva = _zerg_larva(self.units)
                            if larva is not None:
                                from sc2.ids.ability_id import AbilityId

                                # 大多数虫族单位是 LARVATRAIN_*，但不是全部：宿主是
                                # TRAIN_SWARMHOST。catalog 里已经记了准确的能力名，
                                # 拼字符串只作兜底。
                                ability = getattr(entry, "production_ability", None)
                                if not ability or ability not in AbilityId.__members__:
                                    ability = f"LARVATRAIN_{entry.sc2_name}"
                                self.do(larva(AbilityId[ability]))
                            else:
                                # 没有幼虫时什么都不会发生：以前这里一声不响（006 P1-8）。
                                self._report_apply_error(intent, "no larva: zerg training needs one")
                        else:
                            unit.train(self._unit_type_id(intent.type_ref))
                    except Exception as exc:
                        self._report_apply_error(intent, f"train failed: {type(exc).__name__}: {exc}")
                elif action == "build" and intent.type_ref is not None and target is not None:
                    try:
                        if intent.type_ref in _GAS_BUILDINGS:
                            target_unit = self._target_unit(target)
                            if target_unit is not None:
                                unit.build_gas(target_unit)
                            else:
                                unit.build(self._unit_type_id(intent.type_ref), _point(target))
                        else:
                            entry = catalog.resolve(intent.type_ref)
                            ability_name = getattr(entry, "production_ability", None)
                            if getattr(entry, "is_addon", False):
                                # 附属建筑（科技实验室/反应堆）由生产建筑自己盖：没有落点，
                                # 也不该派农民。少了这条分支，坦克/女妖/大和这些要求 techlab
                                # 的单位永远造不出来。
                                # unit.build(type) 对附属建筑实测无声无息（真机里星港重试 6 次、
                                # 350 秒没有任何反应，也没有报错），改用 catalog 里给出的
                                # production_ability 直接下能力指令。
                                from sc2.ids.ability_id import AbilityId

                                if ability_name:
                                    self.do(unit(AbilityId[ability_name]))
                                else:
                                    unit.build(self._unit_type_id(intent.type_ref))
                            elif intent.type_ref == "terran/command_center" and intent.reason == "campaign_expand":
                                spot = _point(target)
                                kind = self._unit_type_id(intent.type_ref)
                                if not await self.can_place_single(kind, spot) or not await self.client.query_pathing(
                                    unit, spot
                                ):
                                    self._report_apply_error(intent, "expansion site blocked or unreachable")
                                    continue
                                unit.build(kind, spot)
                            elif (
                                intent.type_ref == "terran/barracks" and intent.reason == "campaign_barracks"
                            ) or intent.reason == "arms_factory":
                                await self._barracks_placement.build(
                                    self, unit, self._unit_type_id(intent.type_ref), _point(target), intent
                                )
                            elif intent.type_ref == "terran/supply_depot":
                                await self._depot_placement.build(
                                    self, unit, self._unit_type_id(intent.type_ref), _point(target), intent
                                )
                            elif intent.type_ref.startswith("zerg/") and ability_name:
                                from sc2.ids.ability_id import AbilityId

                                # 虫族这条分支原来直接把原始坐标交给 SC2，而人族/星灵那条
                                # 会先 find_placement。落点不合法时 SC2 静默丢弃：真机里
                                # "造飞龙"连着 5 次说"已开始建孵化池"，一座也没出现，
                                # apply_errors 里干干净净。
                                zerg_type = self._unit_type_id(intent.type_ref)
                                zerg_spot = None
                                try:
                                    zerg_spot = await self.find_placement(
                                        zerg_type, near=_point(target), max_distance=12
                                    )
                                except Exception as exc:
                                    self._report_apply_error(intent, f"find_placement failed: {exc}")
                                self.do(
                                    unit(
                                        AbilityId[ability_name],
                                        zerg_spot if zerg_spot is not None else _point(target),
                                    )
                                )
                            else:
                                if intent.type_ref == "terran/barracks":
                                    self._barracks_placement.issued.pop(int(unit.tag), None)
                                build_type = self._unit_type_id(intent.type_ref)
                                placement = None
                                try:
                                    placement = await self.find_placement(
                                        build_type,
                                        near=_point(target),
                                        max_distance=10,
                                    )
                                except Exception:
                                    placement = None
                                build_target = placement if placement is not None else _point(target)
                                unit.build(build_type, build_target)
                    except Exception as exc:
                        self._report_apply_error(intent, f"build failed: {type(exc).__name__}: {exc}")
                elif action == "research" and intent.type_ref is not None:
                    try:
                        if intent.reason in {"arms_stimpack", "arms_combat_shield"}:
                            from sc2.ids.ability_id import AbilityId

                            self.do(unit(AbilityId[catalog.resolve(intent.type_ref).research_ability]))
                        else:
                            unit.research(self._upgrade_id(intent.type_ref))
                    except Exception as exc:
                        self._report_apply_error(intent, f"research failed: {type(exc).__name__}: {exc}")
                elif action == "morph" and intent.type_ref is not None:
                    try:
                        if intent.type_ref in _GAS_BUILDINGS:
                            target_unit = self._target_unit(target) if target is not None else None
                            if target_unit is not None:
                                unit.build_gas(target_unit)
                        else:
                            entry = catalog.resolve(intent.type_ref)
                            ability_name = _MORPH_ABILITY_BY_TYPE.get(
                                intent.type_ref, getattr(entry, "production_ability", None)
                            )
                            if ability_name:
                                from sc2.ids.ability_id import AbilityId

                                try:
                                    ability_id = AbilityId[ability_name]
                                except KeyError:
                                    ability_id = AbilityId[f"MORPHTO{entry.sc2_name}_{entry.sc2_name}"]
                                # 变态一旦无声无息，光看 apply_errors 是空的：命令发出去了、
                                # 没抛异常、游戏里什么也没有。把"SC2 此刻到底允不允许这个
                                # 能力"记下来，才有能证伪的观测量。
                                try:
                                    # 签名是 list[Unit] -> list[list[AbilityId]]：传单个单位
                                    # 也不会报错，但返回的是"列表的列表"，直接 in 判断永远 False。
                                    # 我第一版就这么写，于是拿到一串毫无意义的 available=False。
                                    per_unit = await self.get_available_abilities([unit])
                                    # 按数值比对：AbilityId 里多个名字可能共用同一个数值，
                                    # 枚举成员相等判断会因此漏判（跳虫的可用列表里就出现过
                                    # MOTHERSHIPCLOAK_ORACLECLOAKFIELD 这种明显是别名的东西）。
                                    values = {int(a.value) for a in per_unit[0]} if per_unit else set()
                                    allowed = int(ability_id.value) in values
                                except Exception as exc:  # pragma: no cover - 诊断路径
                                    allowed = None
                                    logger.warning("get_available_abilities failed: %s", exc)
                                logger.info(
                                    "morph %s: unit=%s tag=%s ability=%s available=%s 该单位当前可用=%s",
                                    intent.type_ref,
                                    getattr(getattr(unit, "type_id", None), "name", "?"),
                                    getattr(unit, "tag", "?"),
                                    ability_name,
                                    allowed,
                                    [a.name for a in (per_unit[0] if per_unit else [])][:24],
                                )
                                if allowed is False:
                                    # SC2 报给单位的是"当前语境下的"能力 id，未必等于枚举表里
                                    # 那个看着对的名字：跳虫带毒爆虫巢时，可用列表里既没有
                                    # MORPHTOBANELING_BANELING(4121) 也没有 80，却有一个 4124
                                    # （枚举名叫 MOTHERSHIPCLOAK_ORACLECLOAKFIELD，显然是错名）。
                                    # 与其继续猜名字，不如用它自己报的：basic 之外只剩一个候选时就用它。
                                    basic = {
                                        "SMART",
                                        "STOP_STOP",
                                        "MOVE_MOVE",
                                        "PATROL_PATROL",
                                        "HOLDPOSITION_HOLD",
                                        "ATTACK_ATTACK",
                                        "SCAN_MOVE",
                                        "BURROWDOWN",
                                    }
                                    candidates = [
                                        a
                                        for a in (per_unit[0] if per_unit else [])
                                        if a.name not in basic and not a.name.startswith("BURROW")
                                    ]
                                    if len(candidates) == 1:
                                        logger.info(
                                            "morph %s: 改用 SC2 自报的能力 %s(%s)",
                                            intent.type_ref,
                                            candidates[0].name,
                                            candidates[0].value,
                                        )
                                        ability_id = candidates[0]
                                        allowed = True
                                    else:
                                        self._report_apply_error(
                                            intent,
                                            f"SC2 现在不允许 {ability_name}（单位 "
                                            f"{getattr(getattr(unit, 'type_id', None), 'name', '?')} "
                                            f"可用能力={[a.name for a in (per_unit[0] if per_unit else [])][:12]}）",
                                        )
                                        continue
                                target_unit = self._target_unit(target) if target is not None else None
                                if target_unit is not None:
                                    self.do(unit(ability_id, target_unit))
                                else:
                                    self.do(unit(ability_id))
                    except Exception as exc:
                        self._report_apply_error(intent, f"morph failed: {type(exc).__name__}: {exc}")

        def _cancel_unit(self, unit: Any, intent: Intent) -> None:
            from sc2.ids.ability_id import AbilityId

            try:
                if getattr(unit, "is_structure", False) and getattr(unit, "build_progress", 1.0) < 1.0:
                    self.do(unit(AbilityId.CANCEL_BUILDINPROGRESS))
                elif getattr(unit, "orders", []):
                    self.do(unit(AbilityId.CANCEL_LAST))
                else:
                    self.do(unit(AbilityId.CANCEL))
            except Exception as exc:
                self._report_apply_error(intent, f"cancel failed: {type(exc).__name__}: {exc}")

        def _use_ability(self, unit: Any, default_ability: str, intent: Intent, target: Any) -> None:
            from sc2.ids.ability_id import AbilityId

            ability_name = str(intent.params.get("ability") or default_ability or "")
            ability_name = ability_name.upper().replace(" ", "_").replace("-", "_")
            try:
                ability_id = AbilityId[ability_name]
            except KeyError:
                self._report_apply_error(intent, f"unknown ability {ability_name!r} for use_ability")
                return
            try:
                if target is None:
                    self.do(unit(ability_id))
                else:
                    # Only a string is a unit reference. _target_unit returns any other
                    # target unchanged, so asking it first handed our own Point2 straight
                    # to burnysc2, which rejects it - which is why use_ability with a
                    # coordinate (warp-in, blink, any ground-targeted ability) could never
                    # have worked. The attack path already got this right; match it.
                    target_unit = self._target_unit(target) if isinstance(target, str) else None
                    if target_unit is not None:
                        self.do(unit(ability_id, target_unit))
                    else:
                        self.do(unit(ability_id, _point(target)))
            except Exception as exc:
                self._report_apply_error(intent, f"use_ability {ability_name} failed: {type(exc).__name__}: {exc}")

        def _target_unit(self, target: Any) -> Any:
            if target is None:
                return None
            if not isinstance(target, str):
                return target
            try:
                tag = int(target)
            except ValueError:
                return None
            for group in (
                list(self.units),
                list(self.structures),
                list(getattr(self, "enemy_units", [])),
                list(getattr(self, "enemy_structures", [])),
                list(getattr(self, "known_enemy_units", [])),
                list(getattr(self, "vespene_geyser", [])),
                list(getattr(self, "mineral_field", [])),
            ):
                for unit in group:
                    if unit.tag == tag:
                        return unit
            return None

        @staticmethod
        def _unit_type_id(type_ref: str):
            from sc2.ids.unit_typeid import UnitTypeId

            entry = catalog.resolve(type_ref)
            return UnitTypeId[entry.sc2_name]

        @staticmethod
        def _upgrade_id(upgrade_ref: str):
            from sc2.ids.upgrade_id import UpgradeId

            entry = catalog.resolve(upgrade_ref)
            return UpgradeId[entry.sc2_name]

    return DriverBot()


# Difficulty names accepted on the command line, mapped to burnysc2's enum. Plain names
# so a player can write --difficulty medium instead of MediumHard-style casing.
_DIFFICULTY_ALIASES = {
    "veryeasy": "VeryEasy",
    "easy": "Easy",
    "medium": "Medium",
    "normal": "Medium",
    "mediumhard": "MediumHard",
    "hard": "Hard",
    "harder": "Harder",
    "veryhard": "VeryHard",
    "cheatvision": "CheatVision",
    "cheatmoney": "CheatMoney",
    "cheatinsane": "CheatInsane",
}


def _resolve_difficulty(name: str, enum: Any) -> Any:
    """Map a friendly difficulty name onto burnysc2's Difficulty enum."""
    key = str(name).strip().lower().replace("_", "").replace("-", "")
    attr = _DIFFICULTY_ALIASES.get(key)
    if attr is None:
        options = ", ".join(sorted(_DIFFICULTY_ALIASES))
        raise ValueError(f"unknown difficulty {name!r}; expected one of: {options}")
    return getattr(enum, attr)


class RealSc2GamePort(Sc2GamePort):
    """Real-machine adapter that runs a local SC2 game and pushes state to a sink.

    ``start`` is BLOCKING: it runs ``sc2.main.run_game`` on the calling thread and only
    returns when the game is over (either the ``game_time_limit`` expired or the match
    ended).  Callers that need a responsive process must run it on their own thread or in
    a separate process - see ``driver/live_service.py``.

    ``submit_intents`` queues semantic intents which the bot applies on the next step.
    Queuing is not execution: an intent that matches no unit, or whose ability the
    CommandPolicy rejects, is recorded in ``last_apply_errors`` instead of silently
    counting as a success.
    """

    def __init__(
        self,
        sc2_path: str | Path | None = None,
        map_name: str = "auto",
        sink: Callable[[RawGameState], Any] | None = None,
        catalog: GameCatalog | None = None,
        policy: CommandPolicy | None = None,
        game_time_limit: int | None = None,
        race: str = "terran",
        realtime: bool = True,
        step_delay: float = 0.04,
        debug_spawn_units: (
            Sequence[tuple[str, int] | tuple[str, int, int] | tuple[str, int, int, str] | tuple[str, int, int, float]]
            | None
        ) = None,
        debug_cheats: Sequence[str] | None = None,
        opponent_race: str = "zerg",
        difficulty: str = "easy",
        random_seed: int | None = None,
    ):
        self.sc2_path = _find_sc2_path(sc2_path)
        self.map_name = map_name
        self.sink = sink
        self.catalog = catalog or GameCatalog.load_all()
        self.policy = policy or CommandPolicy.load()
        self.game_time_limit = game_time_limit
        self.race = race
        # The opponent was hardcoded to an easy zerg computer, so "play a normal-difficulty
        # match" was not expressible at all.
        self.opponent_race = opponent_race
        self.difficulty = difficulty
        self.random_seed = random_seed
        # run_game's return value was discarded, which meant nothing in the system could
        # answer the one question a match exists to answer: did we win?
        self.last_result: str | None = None
        self.realtime = realtime
        self.step_delay = step_delay
        self.debug_spawn_units = list(debug_spawn_units or [])
        self.debug_cheats = list(debug_cheats or [])
        self.map_geometry: dict[str, Any] | None = None
        self.last_apply_errors: list[dict[str, Any]] = []
        # Driver event stream (ADR-0035): callbacks append here, the pipeline consumes at
        # every frame boundary. Bounded so a long game cannot grow it without limit.
        self._event_buffer: deque[GameEvent] = deque(maxlen=_MAX_DRIVER_EVENTS)
        self._event_counter = 0
        self._command_queue: queue.Queue[Intent] = queue.Queue()
        self._running = False

    def start(self) -> None:
        report = probe_environment(self.sc2_path)
        if not report["sc2_exists"]:
            raise OSError(f"StarCraft II not found at {self.sc2_path!s}; set SC2PATH or install the game.")
        if not report["burnysc2_installed"]:
            raise OSError("burnysc2 is not installed; run `python -m pip install -e '.[driver]'`.")
        if self._running:
            return
        external_port = os.environ.get("SC2_EXTERNAL_PORT")
        if external_port is not None:
            from .external_sc2 import install

            try:
                install(int(external_port))
            except ValueError as exc:
                raise ValueError("Invalid SC2_EXTERNAL_PORT: " + external_port) from exc
        self._running = True
        try:
            self._run_game()
        finally:
            self._running = False

    def _run_game(self) -> None:
        from sc2.data import Difficulty, Race
        from sc2.main import run_game
        from sc2.maps import Map, get
        from sc2.player import Bot, Computer

        def _geometry_callback(geometry: dict[str, Any]) -> None:
            self.map_geometry = geometry

        def _apply_error_callback(error: dict[str, Any]) -> None:
            seq = self.last_apply_errors[-1]["error_seq"] + 1 if self.last_apply_errors else 1
            self.last_apply_errors.append({**error, "error_seq": seq})
            del self.last_apply_errors[:-_MAX_APPLY_ERRORS]
            logger.warning("intent had no effect: %s", error)

        from .sc2_mapping import _sc2_name_to_type_ref, _type_ref_for_sc2

        type_mapping = _sc2_name_to_type_ref(self.catalog)

        def _event_callback(event: dict[str, Any]) -> None:
            self._event_counter += 1
            self._event_buffer.append(
                GameEvent(
                    event_id=self._event_counter,
                    seq=0,
                    game_time=float(event.get("game_time") or 0.0),
                    kind=str(event.get("kind", "")),
                    payload=dict(event.get("payload") or {}),
                )
            )

        def _type_ref_fn(unit: Any) -> str | None:
            return _type_ref_for_sc2(unit, self.catalog, type_mapping)

        bot = _make_driver_bot(
            self.sink,
            self._command_queue,
            self.catalog,
            self.policy,
            debug_spawn_units=self.debug_spawn_units,
            geometry_callback=_geometry_callback,
            debug_cheats=self.debug_cheats,
            step_delay=self.step_delay,
            apply_error_callback=_apply_error_callback,
            event_callback=_event_callback,
            type_ref_fn=_type_ref_fn,
        )
        map_path = Path(self.map_name)
        if self.map_name == "auto":
            auto_map = resolve_auto_map(self.sc2_path)
            if auto_map is None:
                raise RuntimeError(f"No .SC2Map found under {self.sc2_path / 'Maps'}; install a map or set --map.")
            map_obj = Map(Path(auto_map))
        elif map_path.is_file():
            map_obj = Map(map_path)
        else:
            try:
                map_obj = get(self.map_name)
            except Exception:
                auto_map = resolve_auto_map(self.sc2_path)
                if auto_map is None:
                    raise RuntimeError(
                        f"Map {self.map_name!r} not found and no .SC2Map under {self.sc2_path / 'Maps'}."
                    ) from None
                map_obj = Map(Path(auto_map))
        player_race = _resolve_race(self.race)
        try:
            enemy_race = Race[self.opponent_race.capitalize()]
        except KeyError:
            raise ValueError(f"unknown opponent race {self.opponent_race!r}") from None
        difficulty = _resolve_difficulty(self.difficulty, Difficulty)
        result = run_game(
            map_obj,
            [Bot(player_race, bot), Computer(enemy_race, difficulty)],
            realtime=self.realtime,
            game_time_limit=self.game_time_limit,
            **({"random_seed": self.random_seed} if self.random_seed is not None else {}),
        )
        # burnysc2 returns the result for a single-bot game, or a list for several.
        if isinstance(result, list):
            result = result[0] if result else None
        self.last_result = None if result is None else str(getattr(result, "name", result))
        logger.info("game finished: result=%s", self.last_result)

    def stop(self) -> None:
        """No-op by design: ``start`` owns a synchronous, finite game loop.

        burnysc2's ``run_game`` offers no supported way to interrupt a running match from
        another thread, so stopping is the responsibility of whoever owns the process:
        ``driver/live_service.py`` terminates the child process.  A method that pretended
        to stop the game would be a lie, hence the explicit no-op.
        """
        return

    def submit_intents(self, intents: Sequence[Intent]) -> Sequence[ApplyResult]:
        """Queue intents for the next ``on_step``.

        ``ok=True`` means "accepted into the queue", not "executed": execution happens in
        the game thread and failures land in ``last_apply_errors``.
        """
        results = []
        for intent in intents:
            self._command_queue.put(intent)
            results.append(ApplyResult(intent_id=intent.intent_id or "", ok=True))
        return results

    def events(self, cursor: int) -> Sequence[GameEvent]:
        """Driver events with ``event_id > cursor`` (ADR-0035).

        Returns the buffered tail without consuming it; the pipeline normally consumes via
        ``consume_events`` on every frame boundary instead.
        """
        return [event for event in self._event_buffer if event.event_id > cursor]

    def consume_events(self) -> list[GameEvent]:
        """Drain the event buffer for the pipeline; consumed events are gone."""
        drained = list(self._event_buffer)
        self._event_buffer.clear()
        return drained

    def read(self) -> RawGameState | None:
        return None
