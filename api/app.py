"""FastAPI application bridging the live pipeline and the browser cockpit."""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from pydantic import BaseModel, Field

from agent import IntentRouter, NoThinkLLMParser, OpenAICompatibleLLMClient
from agent.asr import ASRClient, create_asr_client
from api.browser_assets import mount_browser
from api.campaign import install_campaign
from api.dialogue import Dialogue
from api.directive_routes import install_directives
from api.game_lifecycle import start_game, sync_session
from api.live_payload import (
    flow_payload,
    health_payload,
    history_payload,
    live_payload,
    macro_payload,
    projection_payload,
    state_payload,
)
from api.mission_preview import from_chat
from api.plan_routes import install_plans, planning_state
from api.posture import install_posture
from api.providers import DEFAULT, LiveProviders
from api.schemas import FlowPatchRequest, TacticsApplyRequest
from api.security import EmptyRequest, install_security_middleware
from api.session_guard import game_id, install_scope
from core.player_control import request_session
from core.user_config import load_config, save_config
from game import GameCatalog, Point2
from game.map_registry import group_maps, scan_maps_dir
from planning import (
    PlanningEngine,
    regions_from_geometry,
)
from planning.battlefield import brief
from runtime import GameSessionController
from tactics import edit_strategy, generate_strategy

BROWSER_STATIC = Path(__file__).resolve().parent.parent / "browser" / "static"


# A local cockpit still should not accept unbounded payloads: one oversized request is
# decoded into memory before any handler runs (12 项里的 #6).
MAX_TEXT = 4000
MAX_AUDIO_BASE64 = 2_000_000
MAX_UNIT_REFS = 200


class CommandRequest(BaseModel):
    quick: bool = False
    message: str = Field(max_length=MAX_TEXT)


class DirectCommandRequest(BaseModel):
    unit_refs: list[str] = Field(max_length=MAX_UNIT_REFS)
    action: str = "move"
    target: dict[str, float]


class MacroRequest(BaseModel):
    enabled: bool


class ASRRequest(BaseModel):
    audio_base64: str = Field(max_length=MAX_AUDIO_BASE64)
    filename: str = "audio.webm"


class VoiceRequest(BaseModel):
    quick: bool = False
    message: str | None = Field(default=None, max_length=MAX_TEXT)
    audio_base64: str | None = Field(default=None, max_length=MAX_AUDIO_BASE64)
    filename: str = "audio.webm"


class OverlayRequest(BaseModel):
    port: int = 8000
    click_through: bool = False


class TacticsGenerateRequest(BaseModel):
    description: str
    race: str = "terran"


class TacticsEditRequest(BaseModel):
    description: str
    strategy: dict[str, Any]
    race: str = "terran"


class SetupConfigRequest(BaseModel):
    sc2_path: str = ""
    race: str = "terran"
    strategy_ref: str = ""
    group_type_ref: str = "terran/scv"
    macro_enabled: bool = False
    macro_interval: float = 2.0
    # 0 = no time limit; see ADR-0037 for why the form must not default to 120.
    game_seconds: int = 0
    overlay: bool = False
    api_key: str = ""
    openai_base_url: str = ""
    llm_model: str = ""


class GameStartRequest(BaseModel):
    map_name: str = "auto"
    game_seconds: int | None = 120
    # Service mode can switch these per game without restarting the process (ADR-0034).
    race: str | None = None
    strategy_ref: str | None = None


class ShutdownRequest(BaseModel):
    """Explicit confirmation, so a stray POST cannot kill a running game."""

    confirm: bool = False


def _mask_secret(secret: str, keep_head: int = 6, keep_tail: int = 4) -> str:
    """Mask a stored secret for display: never return the full value over HTTP."""
    if not secret:
        return ""
    if len(secret) <= keep_head + keep_tail:
        return "*" * len(secret)
    return f"{secret[:keep_head]}...{secret[-keep_tail:]}"


def _command_archive_enabled() -> bool:
    """指令存档默认关闭（避免污染仓库），设置 SC2_COMMAND_ARCHIVE 即开启。"""
    return bool(os.environ.get("SC2_COMMAND_ARCHIVE"))


def _runtime_reply(runtime: dict[str, Any]) -> str:
    """执行结果 -> 一句玩家能读的话。纯函数，单独测试。

    这里有过真实事故：执行层失败时只回 {"ok": false, "error": "..."}，前端拿不到
    reply/message 就退回显示动作名——界面上出现过两个字 "runtime_op"。
    """
    text = runtime.get("message")
    if text:
        return str(text)
    error_text = runtime.get("error")
    if error_text:
        return f"没做成：{error_text}"
    return "好的，已执行。"


_state_payload = state_payload


@dataclass(slots=True)
class AppDeps:
    """Per-app mutable state that used to be module globals (A6).

    LiveProviders holds the callbacks injected by run.py; AppDeps composes it with the
    router/planning/ASR/session objects created for THIS app.  Two create_app() calls thus
    have independent state, which module globals could never provide.
    """

    providers: LiveProviders
    router: IntentRouter = field(
        default_factory=lambda: IntentRouter(
            llm_parser=NoThinkLLMParser(
                llm_client=OpenAICompatibleLLMClient() if os.environ.get("OPENAI_API_KEY") else None
            )
        )
    )
    planning: PlanningEngine = field(default_factory=lambda: PlanningEngine(GameCatalog.load_all()))
    projection: Any = None
    asr_client: ASRClient = field(default_factory=create_asr_client)
    last_tactic_strategy: dict[str, Any] | None = None
    last_tactic_session: str | None = None
    session_controller: GameSessionController = field(default_factory=GameSessionController)

    def __post_init__(self) -> None:
        if self.providers.default_instance_id:
            self.router.default_instance_id = self.providers.default_instance_id
            self.router.llm_parser.default_instance_id = self.providers.default_instance_id
        if self.providers.default_group_id:
            self.router.default_group_id = self.providers.default_group_id


_projection_payload = projection_payload


def _maps_payload() -> dict[str, Any]:
    maps_dir = None
    env_path = os.environ.get("SC2PATH")
    if env_path:
        candidate = Path(env_path) / "Maps"
        if candidate.is_dir():
            maps_dir = candidate
    if maps_dir is None:
        saved = load_config()
        if saved.sc2_path:
            candidate = Path(saved.sc2_path) / "Maps"
            if candidate.is_dir():
                maps_dir = candidate
    if maps_dir is None:
        return {"maps": {}}
    return {"maps": group_maps(scan_maps_dir(maps_dir))}


def create_app(providers: LiveProviders | None = None, *, llm_client: Any = None) -> FastAPI:
    p = providers if providers is not None else DEFAULT
    deps = AppDeps(providers=p)
    if llm_client is not None:
        deps.router.llm_parser.llm_client = llm_client
    app = FastAPI(title="sc2_agent_next live cockpit", version=version("sc2-agent-next"))

    from threading import Lock

    lifecycle_lock = Lock()
    install_scope(app, p)
    install_directives(app, p, deps.router.llm_parser.llm_client)
    install_campaign(app, p, deps.router.llm_parser.llm_client)
    install_posture(app, p, deps.router.llm_parser.llm_client)
    install_security_middleware(app)

    dialogue = Dialogue(app, p, deps.router.llm_parser.llm_client)
    advise = install_plans(app, p, deps.planning, deps.router.llm_parser.llm_client, dialogue)

    def _route_message(message: str, quick: bool = False) -> dict[str, Any]:
        sid = request_session.get()
        snapshot = _state_payload(p)
        if sid and snapshot.get("session_id") != sid:
            return {"action": "rejected", "ok": False, "error": "对局已变化，未执行。"}
        ticket, history = dialogue.begin(sid) if sid else (0, "")
        result = dialogue.special(message, snapshot, advise, ticket, history, quick=quick)
        private = result is not None
        if result is None and sid:
            result = from_chat(message, snapshot, advise, deps.router)
        if result is None:
            situation = brief(snapshot) if sid else ""
            result = deps.router.route(message, situation=situation, history=history)
        if sid and sid != game_id(p):
            return {"action": "rejected", "ok": False, "error": "对局已变化，旧回复已丢弃。"}
        if (
            sid
            and not result.get("memory_cleared")
            and not result.get("preference_changed")
            and not dialogue.valid(sid, ticket)
            and result.get("action") in {"chat", "preview"}
        ):
            return {"action": "rejected", "ok": False, "error": "对话记忆已清空，旧回复已丢弃。"}
        action = result.get("action")
        if (
            action in {"flow_patch", "runtime_op", "tactics_apply"}
            and sid is not None
            and (not sid or game_id(p) != sid)
        ):
            return {"action": "rejected", "ok": False, "error": "对局已变化或未就绪，未执行。"}
        if action == "flow_patch" and p.flow_editor is None or action == "runtime_op" and not p.runtime_command_handler:
            return {**result, "ok": False, "error": "当前没有真实执行器，未执行。"}
        if action == "runtime_op":
            unit = result["op_payload"].get("type_ref")
            if unit and p.live_state_provider:
                players = (p.live_state_provider() or {}).get("players") or {}
                player = players.get("0") or players.get(0, {})
                if player.get("race") and not unit.startswith(player["race"] + "/"):
                    return {"action": "rejected", "ok": False, "error": "当前种族不支持指定单位或建筑。"}
        if action == "tactics_apply" and sid is not None and deps.last_tactic_session != sid:
            return {"action": "rejected", "ok": False, "error": "战术草稿属于其他对局，请重新预览。"}

        if result.get("action") == "flow_patch" and p.flow_editor is not None:
            patch = result["patch"]
            edit = p.flow_editor.apply_patch(patch)
            result["edit"] = {"ok": edit.ok, "errors": edit.errors}
            result["ok"] = edit.ok
            # 旧前压策略保留显式攻击；持续策略等待自身集结条件，不能绕过兵力门槛。
            pushed: dict[str, Any] | None = None
            if (
                edit.ok
                and patch.get("op") in ("attach_strategy", "switch_strategy")
                and str(patch.get("strategy_ref", "")).endswith("push")
                and patch.get("strategy_ref") != "sustain_push"
                and p.runtime_command_handler is not None
            ):
                pushed = p.runtime_command_handler({"op": "macro_command", "command": "attack_move"})
                result["push"] = pushed
                if not pushed.get("ok"):
                    result["ok"] = False
                    result["status"] = "partial"
                    result["reply"] = "策略已切换，即时前压未提交。" + str(pushed.get("error", ""))
            if edit.ok and result.get("retreat_group_id"):
                payload = {"op": "macro_command", "command": "retreat", "group_id": result["retreat_group_id"]}
                runtime = (
                    p.runtime_command_handler(payload)
                    if p.runtime_command_handler
                    else {"ok": False, "error": "执行器未配置"}
                )
                result["runtime"] = runtime
                result["ok"] = runtime.get("ok", False)
                result["reply"] = _runtime_reply(runtime)
            if not result.get("reply"):
                if pushed and pushed.get("message"):
                    result["reply"] = f"已切换到前压策略；{pushed['message']}"
                elif edit.ok:
                    result["reply"] = "好的，策略已切换。"
                else:
                    result["reply"] = f"策略没切成：{'; '.join(edit.errors) or '未知原因'}"
        if result.get("action") == "query_state":
            result["reply"] = brief(snapshot).splitlines()[0]
            if result.get("quantity_ref"):
                players = (_state_payload(p).get("players") or {}) if sid else {}
                player = players.get("0") or players.get(0, {})
                if player.get("race") == "terran":
                    n = min(
                        int(player.get("minerals", 0)) // 50,
                        max(0, int(player.get("supply_cap", 0)) - int(player.get("supply_used", 0))),
                    )
                    result["reply"] += f"按当前矿和人口最多容纳 {n} 个枪兵，未扣除其他订单或检查产能。未下单。"
            result["ok"] = True
        if result.get("action") == "runtime_op" and p.runtime_command_handler is not None:
            runtime = p.runtime_command_handler(result.get("op_payload", {}))
            result["runtime"] = runtime
            result["ok"] = runtime.get("ok", False)
            # 玩家不该读到内部标识符。执行层失败时只给 {"ok": false, "error": "..."}，
            # 前端拿不到 reply/message 就退回 action 名——界面上真的显示过 "runtime_op"。
            if not result.get("reply"):
                result["reply"] = _runtime_reply(runtime)
        if result.get("action") == "tactics_generate":
            try:
                spec = generate_strategy(
                    result.get("description", ""),
                    result.get("race", "terran"),
                    llm_client=deps.router.llm_parser.llm_client,
                )
                if sid is not None and sid != game_id(p):
                    return {"ok": False, "action": "rejected", "error": "对局已变化，请重新生成战术。"}
                result["strategy"] = spec.model_dump()
                deps.last_tactic_strategy = spec.model_dump()
                deps.last_tactic_session = sid
            except Exception as exc:
                result["action"] = "rejected"
                result["error"] = str(exc)
        if result.get("action") == "tactics_edit":
            if deps.last_tactic_strategy is None or deps.last_tactic_session != sid:
                result["action"] = "rejected"
                result["error"] = "请先生成或加载一个战术脚本"
            else:
                try:
                    spec = edit_strategy(
                        result.get("description", ""),
                        deps.last_tactic_strategy,
                        result.get("race", "terran"),
                        llm_client=deps.router.llm_parser.llm_client,
                    )
                    if sid is not None and sid != game_id(p):
                        return {"ok": False, "action": "rejected", "error": "对局已变化，请重新生成战术。"}
                    result["strategy"] = spec.model_dump()
                    deps.last_tactic_strategy = spec.model_dump()
                    deps.last_tactic_session = sid
                except Exception as exc:
                    result["action"] = "rejected"
                    result["error"] = str(exc)
        if result.get("action") == "tactics_apply":
            if deps.last_tactic_strategy is None:
                result["action"] = "rejected"
                result["error"] = "请先生成或加载一个战术脚本"
            elif p.tactics_apply_handler is None:
                result["action"] = "rejected"
                result["error"] = "战术应用通道未配置"
            else:
                result["apply"] = p.tactics_apply_handler(
                    deps.last_tactic_strategy,
                    "custom",
                    deps.router.default_group_id,
                )
        if result.get("action") in {"rejected", "unknown"}:
            result["ok"] = False
            result.setdefault("error", "、".join(result.get("errors", [])) or "未识别指令")
        if result.get("action") == "tactics_apply" and "apply" in result:
            result["ok"] = bool(result["apply"].get("ok"))
        # 指令存档（P2）：只追加一条 JSONL，不改变任何执行语义。存档失败只记日志。
        # 参考项目提案通道的原则："不可接受，但必须可见——agent 要学、用户要诊断"。
        if sid:
            dialogue.remember(sid, ticket, message, result)
        if not private and _command_archive_enabled():
            from core.command_archive import append_record, default_archive_path, to_record

            append_record(default_archive_path(), to_record(message, result))
        return result

    @app.get("/api/catalog/names")
    def catalog_names() -> dict[str, Any]:
        """type_ref -> Chinese display name.

        The cockpit shows unit and building ids in events, attribution and summaries; without
        this the player reads internal identifiers like terran/marine (005 U7).
        """
        catalog = deps.planning.catalog
        names: dict[str, str] = {}
        for registry in (catalog.units, catalog.buildings, catalog.upgrades):
            for entry in registry:
                if entry.display_name_zh:
                    names[entry.id] = entry.display_name_zh
        return {"names": names}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return health_payload(p)

    @app.get("/api/setup/status")
    def setup_status() -> dict[str, Any]:
        cfg = load_config()
        env = (
            p.setup_status_handler()
            if p.setup_status_handler is not None
            else {"sc2_exists": False, "sc2_path": "", "map_found": False}
        )
        active_llm = bool(os.environ.get("OPENAI_API_KEY"))
        saved_llm = bool(cfg.api_key)
        return {
            "saved": {
                "sc2_path": cfg.sc2_path,
                "race": cfg.race,
                "strategy_ref": cfg.strategy_ref,
                "group_type_ref": cfg.group_type_ref,
                "macro_enabled": cfg.macro_enabled,
                "macro_interval": cfg.macro_interval,
                "game_seconds": cfg.game_seconds,
                "overlay": cfg.overlay,
                # Never echo the secret back: the browser only needs to know whether one
                # is stored, plus enough of it to recognise which key it is.
                "api_key_masked": _mask_secret(cfg.api_key),
                "has_api_key": saved_llm,
                "openai_base_url": cfg.openai_base_url,
                "llm_model": cfg.llm_model,
            },
            "llm_configured": active_llm,
            "saved_llm_configured": saved_llm,
            "llm_requires_restart": saved_llm and not active_llm,
            "env": env,
        }

    @app.post("/api/setup/config")
    def setup_config(req: SetupConfigRequest) -> dict[str, Any]:
        from core.user_config import UserConfig

        cfg = load_config()
        # An empty api_key means "keep the stored one": the status endpoint no longer
        # hands the secret to the browser, so the browser cannot send it back.
        api_key = req.api_key or cfg.api_key
        cfg = UserConfig(
            sc2_path=req.sc2_path,
            race=req.race,
            strategy_ref=req.strategy_ref,
            group_type_ref=req.group_type_ref,
            macro_enabled=req.macro_enabled,
            macro_interval=req.macro_interval,
            game_seconds=req.game_seconds,
            overlay=req.overlay,
            api_key=api_key,
            openai_base_url=req.openai_base_url,
            llm_model=req.llm_model,
        )
        save_config(cfg)
        saved = req.model_dump()
        saved["api_key"] = _mask_secret(api_key)
        saved["has_api_key"] = bool(api_key)
        return {"ok": True, "saved": saved}

    @app.post("/api/tactics/generate")
    def tactics_generate(req: TacticsGenerateRequest) -> dict[str, Any]:
        sid = game_id(p)
        try:
            spec = generate_strategy(
                req.description,
                req.race,
                llm_client=deps.router.llm_parser.llm_client,
            )
            if game_id(p) != sid:
                return {"ok": False, "error": "对局已变化，请重新生成战术。"}
            deps.last_tactic_strategy = spec.model_dump()
            deps.last_tactic_session = sid
            return {"ok": True, "strategy": spec.model_dump()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @app.post("/api/tactics/edit")
    def tactics_edit(req: TacticsEditRequest) -> dict[str, Any]:
        sid = game_id(p)
        try:
            spec = edit_strategy(
                req.description,
                req.strategy,
                req.race,
                llm_client=deps.router.llm_parser.llm_client,
            )
            if game_id(p) != sid:
                return {"ok": False, "error": "对局已变化，请重新生成战术。"}
            deps.last_tactic_strategy = spec.model_dump()
            deps.last_tactic_session = sid
            return {"ok": True, "strategy": spec.model_dump()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @app.post("/api/tactics/apply")
    def tactics_apply(req: TacticsApplyRequest) -> dict[str, Any]:
        if p.tactics_apply_handler is None:
            return {"ok": False, "error": "战术应用通道未配置"}
        return p.tactics_apply_handler(req.strategy, req.instance_id, req.group_id)

    @app.get("/api/tactics/list")
    def tactics_list() -> dict[str, Any]:
        strategies = p.tactics_list_handler() if p.tactics_list_handler is not None else []
        return {"strategies": strategies}

    @app.get("/api/plan/context")
    def plan_context() -> dict[str, Any]:
        geometry = p.map_geometry_provider() if p.map_geometry_provider is not None else None
        map_context = deps.planning.context()
        if geometry and geometry.get("start_locations"):
            derived = regions_from_geometry(geometry, planning_state(_state_payload(p)))
            if derived:
                map_context["regions"] = derived
        return {
            "map": map_context,
            "state": planning_state(_state_payload(p)).model_dump(),
            "map_geometry": geometry,
            **_maps_payload(),
        }

    @app.get("/api/maps")
    def maps() -> dict[str, Any]:
        return _maps_payload()

    @app.get("/api/state")
    def state() -> dict[str, Any]:
        return _state_payload(p)

    @app.get("/api/live")
    def live() -> dict[str, Any]:
        """One poll for the cockpit (Q5): state+flow+projection+history+macro+health."""
        return live_payload(p, deps)

    @app.get("/api/projection")
    def projection() -> dict[str, Any]:
        return live_payload(p, deps)["projection"]

    @app.get("/api/flow")
    def flow() -> dict[str, Any]:
        return flow_payload(p)

    @app.get("/api/history")
    def history() -> dict[str, Any]:
        return history_payload(p)

    @app.post("/api/asr/transcribe")
    def asr_transcribe(req: ASRRequest) -> dict[str, Any]:
        try:
            audio = base64.b64decode(req.audio_base64)
            text = deps.asr_client.transcribe(audio, req.filename)
            return {"ok": True, "text": text}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @app.get("/api/macro")
    def macro_status() -> dict[str, Any]:
        return macro_payload(p)

    @app.post("/api/macro")
    def macro_update(req: MacroRequest) -> dict[str, Any]:
        if p.macro_handler is None:
            return {"ok": False, "error": "运营指令通道未配置"}
        return p.macro_handler(req.enabled)

    @app.post("/api/command/direct")
    def direct_command(req: DirectCommandRequest) -> dict[str, Any]:
        if p.direct_command_handler is None:
            return {"ok": False, "error": "直接指挥通道未配置"}
        target = Point2(float(req.target.get("x", 0.0)), float(req.target.get("y", 0.0)))
        return p.direct_command_handler(req.unit_refs, req.action, target)

    @app.post("/api/overlay/open")
    def overlay_open(req: OverlayRequest) -> dict[str, Any]:
        if p.overlay_opener is None:
            return {"ok": False, "error": "悬浮窗通道未配置"}
        return p.overlay_opener(req.port, req.click_through)

    @app.post("/api/shutdown")
    def shutdown(req: ShutdownRequest | None = None) -> dict[str, Any]:
        if req is None or not req.confirm:
            return {"ok": False, "error": 'shutdown requires {"confirm": true}'}
        if p.shutdown_handler is None:
            return {"ok": False, "error": "关闭通道未配置"}
        p.shutdown_handler()
        return {"ok": True}

    @app.post("/api/voice")
    def voice(req: VoiceRequest) -> dict[str, Any]:
        text = req.message
        if req.audio_base64:
            try:
                audio = base64.b64decode(req.audio_base64)
                text = deps.asr_client.transcribe(audio, req.filename)
            except Exception as exc:
                return {"ok": False, "error": f"ASR failed: {exc}"}
        if not text or not text.strip():
            return {"ok": False, "error": "语音内容为空"}
        result = _route_message(text.strip(), req.quick)
        result["text"] = text.strip()
        return result

    @app.post("/api/command")
    def command(req: CommandRequest) -> dict[str, Any]:
        return _route_message(req.message, req.quick)

    @app.post("/api/flow/patch")
    def flow_patch(req: FlowPatchRequest) -> dict[str, Any]:
        if p.flow_editor is None:
            return {"ok": False, "error": "Flow 编辑器未配置"}
        edit = p.flow_editor.apply_patch(req.model_dump(exclude_none=True))
        return {"ok": edit.ok, "errors": edit.errors}

    @app.get("/api/game/status")
    def game_status() -> dict[str, Any]:
        sync_session(deps.session_controller, p.live_game_service)
        if p.live_game_service is None:
            return {"running": False, "service": False, "session": deps.session_controller.status}
        return {**p.live_game_service.status(), "session": deps.session_controller.status}

    @app.post("/api/game/start")
    def game_start(req: GameStartRequest) -> dict[str, Any]:
        with lifecycle_lock:
            return start_game(deps.session_controller, p.live_game_service, req)

    @app.post("/api/game/stop")
    def game_stop(request: Request, req: EmptyRequest | None = None) -> dict[str, Any]:
        if p.live_game_service is None:
            return {"ok": False, "error": "常驻服务未启用（用 --service 启动，见 ADR-0034）"}
        with lifecycle_lock:
            sid = getattr(p.live_game_service, "session_id", None)
            if sid and request.headers.get("x-sc2-session") != sid:
                return {"ok": False, "error": "对局已变化，未结束当前对局。"}
            stopped = p.live_game_service.stop_game()
            if stopped:
                deps.session_controller.stop()
            return {"ok": stopped, "running": p.live_game_service.running, "session": deps.session_controller.status}

    mount_browser(app, BROWSER_STATIC)

    return app


app = create_app()
