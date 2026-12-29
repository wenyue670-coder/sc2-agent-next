"""训练一个单位时，此刻到底该做哪一件事。

这段判断原本长在 LivePipeline.train_unit_now 里，和"提交意图""排队""加锁"缠在一起，
于是唯一的验证方式是开一局游戏。它其实是纯的：给定目录、当前状态、种族与请求，
答案就确定了——所以把"决定"和"执行"分开，决定这半边可以毫秒级地单独测。

判断顺序本身就是今晚的教训清单：
  1. 不认识的单位            -> 直说
  2. 建筑前置没齐            -> 先补前置（否则训练指令会永远排队，什么也不会发生）
  3. 资源不够                -> 直说，别回"好的"然后无事发生
  4. 人口卡住                -> 先补供给（玩家看到的红字，日志里也要有）
  5. 变态/合体单位           -> 先有母体再变态，母体不是建筑，不能拿去盖
  6. 没有空闲生产建筑        -> 排队，但保留玩家要的数量
  7. 以上都过                -> 真的训练
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from game import GameCatalog, GameState
from runtime.tech import explain_chain, missing_prerequisites, morph_source

PlanKind = Literal["unknown", "prerequisite", "unaffordable", "supply", "morph", "queue", "train"]

MAX_BATCH = 8


@dataclass(frozen=True, slots=True)
class TrainingPlan:
    """决定的结果。执行层只需要照着 kind 分派，不再重复判断。"""

    kind: PlanKind
    type_ref: str
    display: str
    count: int = 1
    message: str = ""
    error: str = ""
    producer_refs: tuple[str, ...] = ()
    missing: tuple[str, ...] = field(default=())
    mother_ref: str = ""
    mother_needed: int = 1


def _display_name(catalog: GameCatalog, type_ref: str) -> str:
    try:
        return catalog.resolve(type_ref).display_name_zh or type_ref
    except KeyError:
        return type_ref


def _completed_buildings(state: GameState) -> set[str]:
    return {b.type_ref for b in state.buildings if b.owner == 0 and (b.progress is None or b.progress >= 1.0)}


def plan_training(
    catalog: GameCatalog,
    state: GameState,
    type_ref: str,
    count: int = 1,
) -> TrainingPlan:
    """算出"现在该做的下一件事"，不产生任何副作用。"""
    count = max(1, min(count, MAX_BATCH))
    try:
        entry = catalog.resolve(type_ref)
    except KeyError:
        return TrainingPlan("unknown", type_ref, type_ref, count, error=f"unknown unit {type_ref!r}")
    display = entry.display_name_zh or type_ref

    # Satisfied facts = our completed buildings plus completed upgrades.  ``state.upgrades``
    # holds completed upgrade ids (e.g. protoss/warp_gate_research), not buildings, so the
    # building-only helper stays building-only and the union happens here.
    owned_facts = _completed_buildings(state) | set(state.upgrades)
    missing = missing_prerequisites(catalog, owned_facts, type_ref)
    if missing:
        chain = explain_chain(catalog, missing)
        return TrainingPlan(
            "prerequisite",
            type_ref,
            display,
            count,
            message=f"要造{display}还缺：{chain}。",
            missing=tuple(missing),
        )

    player = state.players.get(0)
    costs = dict(entry.costs or {})
    need_minerals, need_vespene = int(costs.get("minerals", 0)), int(costs.get("vespene", 0))
    if player is not None and (player.minerals < need_minerals or player.vespene < need_vespene):
        return TrainingPlan(
            "unaffordable",
            type_ref,
            display,
            count,
            message=(
                f"资源还不够：{display}要 {need_minerals} 矿 {need_vespene} 气，"
                f"现在只有 {player.minerals}/{player.vespene}。已排队，攒够就造。"
            ),
        )

    supply_cost = int(entry.supply_cost or 0)
    if player is not None and supply_cost > 0 and player.supply_cap - player.supply_used < supply_cost:
        return TrainingPlan(
            "supply",
            type_ref,
            display,
            count,
            message=(f"人口卡住了（{player.supply_used}/{player.supply_cap}，{display}还要 {supply_cost} 人口）。"),
        )

    morph = morph_source(catalog, type_ref)
    if morph is not None:
        mother_ref, needed = morph
        return TrainingPlan(
            "morph",
            type_ref,
            display,
            count,
            mother_ref=mother_ref,
            mother_needed=needed,
        )

    producers = tuple(
        b.building_ref
        for b in state.buildings
        if b.owner == 0
        and b.type_ref in entry.produced_by
        and not (b.production or {}).get("queue")
        and (b.progress is None or b.progress >= 1.0)
    )
    if not producers:
        return TrainingPlan(
            "queue",
            type_ref,
            display,
            count,
            message=("已排队：生产建筑就绪后自动训练" if count == 1 else f"已排队：生产建筑就绪后自动训练{count}个"),
        )

    # One batch must also fit this order's real cost: minerals, gas and per-order supply.
    # A zero-cost dimension is skipped (never divide by zero); positive costs use floor.
    # TrainingPlan.count keeps the requested count; only producer_refs is truncated, so the
    # existing CommandService can queue ``count - len(producer_refs)`` leftovers.
    take = min(count, len(producers))
    if player is not None:
        if need_minerals > 0:
            take = min(take, player.minerals // need_minerals)
        if need_vespene > 0:
            take = min(take, player.vespene // need_vespene)
        if supply_cost > 0:
            supply_left = max(0, player.supply_cap - player.supply_used)
            take = min(take, supply_left // supply_cost)
    queued = count - take
    return TrainingPlan(
        "train",
        type_ref,
        display,
        count,
        message=f"好的，训练{take}个{display}" + (f"，另外{queued}个已排队" if queued else ""),
        producer_refs=producers[:take],
    )


def describe(plan: TrainingPlan) -> dict[str, Any]:
    """给日志/调试用的一行摘要。"""
    return {"kind": plan.kind, "unit": plan.type_ref, "count": plan.count, "message": plan.message}


WORKER_TYPES = frozenset({"terran/scv", "protoss/probe", "zerg/drone"})


@dataclass(frozen=True, slots=True)
class StructurePlan:
    """要盖几座建筑、谁去盖、盖在哪。"""

    ok: bool
    type_ref: str = ""
    display: str = ""
    worker_refs: tuple[str, ...] = ()
    targets: tuple[tuple[float, float], ...] = ()
    message: str = ""
    error: str = ""


@dataclass(frozen=True, slots=True)
class UnitOrderPlan:
    """让哪些单位去哪个点。侦察与全军压上共用这一种形状。"""

    ok: bool
    action: str = ""
    unit_refs: tuple[str, ...] = ()
    target: tuple[float, float] | None = None
    message: str = ""
    error: str = ""


def structure_center(building: Any) -> tuple[float, float] | None:
    """建筑中心；放置信息解析不出来时返回 None，由调用方决定退路。"""
    placement = getattr(building, "placement", None)
    if placement is None or not placement.resolved or placement.tl is None or placement.br is None:
        return None
    return (
        (placement.tl.x + placement.br.x + 1) / 2.0,
        (placement.tl.y + placement.br.y + 1) / 2.0,
    )


def placement_targets(anchor: Any, count: int, fallback: tuple[float, float]) -> tuple[tuple[float, float], ...]:
    """同一帧里下多座建筑时，落点必须各自错开。

    真机实测"造两个地堡"只建出一座：两条 build 意图指向同一个格子，SC2 静默丢掉第二条。
    """
    center = structure_center(anchor) or fallback
    return tuple((center[0] + 3.0 + 3.0 * float(i % 3), center[1] + 3.0 + 3.0 * float(i // 3)) for i in range(count))


def _own(state: GameState, predicate: Any) -> list[Any]:
    return [u for u in state.units if u.owner == 0 and predicate(u)]


def plan_structure(
    catalog: GameCatalog,
    state: GameState,
    town_hall_type: str,
    type_ref: str,
    count: int = 1,
    max_batch: int = 4,
) -> StructurePlan:
    """选锚点、选农民、算落点。全部可以离线验证。"""
    if not type_ref:
        return StructurePlan(False, error="没说要造什么建筑")
    try:
        entry = catalog.resolve(type_ref)
    except KeyError:
        return StructurePlan(False, type_ref=type_ref, error=f"目录里没有这个建筑：{type_ref}")
    anchors = [b for b in state.buildings if b.owner == 0]
    workers = _own(state, lambda u: u.type_ref in WORKER_TYPES)
    if not anchors or not workers:
        return StructurePlan(False, type_ref=type_ref, error="现在没有可用的基地或农民")
    # 锚点必须是主基地：虫族实测里 buildings[0] 是建在气泉上的气矿，
    # 以它为原点算出来的落点不可建造，SC2 会静默丢弃——没有报错，也没有建筑。
    preferred = [b for b in anchors if b.type_ref == town_hall_type] or anchors
    idle = [w for w in workers if not w.orders] or workers
    wanted = max(1, min(count, max_batch))
    fallback = (float(idle[0].pos.x), float(idle[0].pos.y))
    display = entry.display_name_zh or type_ref
    return StructurePlan(
        True,
        type_ref=type_ref,
        display=display,
        worker_refs=tuple(idle[i % len(idle)].unit_ref for i in range(wanted)),
        targets=placement_targets(preferred[0], wanted, fallback),
        message=f"好的，建造{wanted}座{display}",
    )


def _enemy_start(start_locations: Any) -> tuple[float, float] | None:
    starts = list(start_locations or [])
    if not starts:
        return None
    first = starts[0]
    return (float(first["x"]), float(first["y"]))


def plan_scout(state: GameState, start_locations: Any) -> UnitOrderPlan:
    """派一个农民去敌方出生点。此前"侦察"只回一个字符串 look，一个农民都没出过门。"""
    target = _enemy_start(start_locations)
    if target is None:
        return UnitOrderPlan(False, "scout", error="地图还没给出敌方出生点，等几秒再试")
    workers = _own(state, lambda u: u.type_ref in WORKER_TYPES)
    if not workers:
        return UnitOrderPlan(False, "scout", error="没有可用的农民")
    scout = next((w for w in workers if not w.orders), workers[0])
    return UnitOrderPlan(
        True,
        "scout",
        unit_refs=(scout.unit_ref,),
        target=target,
        message=f"好的，派 1 个农民去 ({target[0]:.0f},{target[1]:.0f}) 侦察",
    )


# Orders that mean "doing its automatic job", not "the player just commanded it".
# BUILD/REPAIR are deliberately NOT in this set: an SCV the player sent to build must not be
# yanked back by the strategy's re-engage timer mid-construction.
_AUTO_ABILITIES = frozenset({"HARVEST_GATHER", "HARVEST_RETURN", "HARVEST_MOVE"})


def is_unit_idle(unit: Any) -> bool:
    """True when a unit has no orders, or only its automatic harvesting ones (ADR-0006 §7)."""
    return not unit.orders or all(order.get("ability", "") in _AUTO_ABILITIES for order in unit.orders)


def has_user_order(unit: Any) -> bool:
    """True when the unit is executing something the player could have ordered."""
    return not is_unit_idle(unit)


def plan_attack_move(state: GameState, start_locations: Any) -> UnitOrderPlan:
    """全部作战单位压向敌方出生点——八连败的根因就是这一步从来没发生过。"""
    target = _enemy_start(start_locations)
    if target is None:
        return UnitOrderPlan(False, "attack_move", error="地图还没给出敌方出生点")
    army = _own(state, lambda u: u.type_ref not in WORKER_TYPES)
    if not army:
        return UnitOrderPlan(False, "attack_move", error="手上还没有作战单位")
    return UnitOrderPlan(
        True,
        "attack_move",
        unit_refs=tuple(u.unit_ref for u in army),
        target=target,
        message=f"好的，{len(army)} 个单位压向敌方出生点 ({target[0]:.0f},{target[1]:.0f})",
    )
