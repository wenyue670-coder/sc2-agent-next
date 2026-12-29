"""Thin CLI wrapper around core.LivePipeline.

main.py is the documented entry point and dispatches "play" here; this file is the
implementation, and calling it directly works too (python run.py --race zerg).
"""

from __future__ import annotations

import argparse
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.logging_setup import setup_logging  # noqa: E402
from core.user_config import CONFIG_PATH, load_config, resolve_startup_settings  # noqa: E402

LOG_DIR = ROOT / "logs"
setup_logging(LOG_DIR)

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    _report = probe_environment()
    if _report["sc2_exists"]:
        os.environ["SC2PATH"] = _report["sc2_path"]

_saved_config = load_config()
if _saved_config.api_key and not os.environ.get("OPENAI_API_KEY"):
    os.environ["OPENAI_API_KEY"] = _saved_config.api_key
if _saved_config.openai_base_url:
    os.environ.setdefault("OPENAI_BASE_URL", _saved_config.openai_base_url)
if _saved_config.llm_model:
    os.environ.setdefault("LLM_MODEL", _saved_config.llm_model)

import uvicorn  # noqa: E402

from api import LiveProviders, create_app  # noqa: E402
from core.live_pipeline import LivePipeline, LivePipelineConfig  # noqa: E402
from core.review_dispatch import accept_review  # noqa: E402
from driver import RealSc2GamePort  # noqa: E402


def _setup_status() -> dict[str, Any]:
    from driver import probe_environment
    from driver.real_game_port import find_sc2_path, resolve_auto_map

    sc2_path = find_sc2_path()
    report = probe_environment(sc2_path)
    auto_map = resolve_auto_map(Path(report["sc2_path"])) if report["sc2_exists"] else None
    return {
        "sc2_exists": report["sc2_exists"],
        "sc2_path": report["sc2_path"],
        "map_found": auto_map is not None,
    }


def _failed_state_payload(message: str) -> dict[str, Any]:
    """A snapshot that says "the game did not start" instead of falling back to demo data.

    Without this the API keeps answering with its synthetic snapshot after a failed start, so the
    browser shows 500 minerals and a player has no way to learn that SC2 never came up: the error
    only existed in this process's stdout (005 U2).
    """
    return {
        "running": False,
        "source": "error",
        "error": message,
        "seq": 0,
        "game_time": 0.0,
        "tick": 0,
        "players": {},
        "units": [],
        "buildings": [],
        "map_layers": {},
    }


def _open_browser(port: int, delay: float = 2.5) -> None:
    """Open the live cockpit (or first-run setup) automatically after the server is ready."""
    time.sleep(delay)
    path = "/setup" if not CONFIG_PATH.exists() else ""
    url = f"http://127.0.0.1:{port}{path}?session={time.time_ns()}"
    print(f"Opening live cockpit: {url}")
    logging.info("Opening live cockpit at %s", url)
    webbrowser.open(url)


def _shutdown() -> None:
    """Exit the whole local app cleanly after the API response is sent."""
    print("Shutdown requested from browser; exiting.")
    logging.info("Shutdown requested from browser; exiting.")
    # A hard exit skipped log flushing and atexit, orphaning the game child; a raised SIGINT
    # lets uvicorn shut down normally and the normal exit path reap it (006 P1-8).
    threading.Timer(0.5, lambda: signal.raise_signal(signal.SIGINT)).start()


def _open_overlay(port: int, click_through: bool) -> dict[str, Any]:
    cmd = [sys.executable, str(ROOT / "tools" / "hud_overlay.py"), "--port", str(port)]
    if click_through:
        cmd.append("--click-through")
    subprocess.Popen(cmd)
    return {"ok": True, "port": port, "click_through": click_through}


def _run_service_mode(args: Any, config: Any, *, overlay: bool = False) -> None:
    """Resident mode: API in this (main) thread, the game in a child process (ADR-0034)."""
    from core.game_service import LiveGameService

    base_config = config.model_dump()
    service = LiveGameService(
        sc2_path=os.environ.get("SC2PATH"),
        base_config=base_config,
    )

    class _ServiceFlowEditor:
        """Adapter: /api/flow/patch expects .ok / .errors, commands cross a queue."""

        def apply_patch(self, patch: dict[str, Any]) -> Any:
            result = service.call("flow_patch", patch)
            return SimpleNamespace(ok=bool(result.get("ok")), errors=list(result.get("errors") or []))

    def _service_apply_tactic(strategy: dict[str, Any], instance_id: str, group_id: str) -> dict[str, Any]:
        return service.call(
            "apply_strategy",
            {"strategy": strategy, "instance_id": instance_id, "group_id": group_id},
        )

    def _service_direct_command(unit_refs: list[str], action: str, target: Any) -> dict[str, Any]:
        return service.call(
            "direct_command",
            {
                "unit_refs": list(unit_refs),
                "action": action,
                "target": {"x": float(target.x), "y": float(target.y)},
            },
        )

    providers = LiveProviders(
        live_game_service=service,
        result_provider=service.result_payload,
        flow_editor=_ServiceFlowEditor(),
        default_instance_id=config.strategy_instance_id,
        default_group_id=config.group_id,
        direct_command_handler=_service_direct_command,
        macro_handler=lambda enabled: service.call("macro_enabled", {"enabled": enabled}),
        macro_status_handler=lambda: service.call("macro_status"),
        overlay_opener=_open_overlay,
        setup_status_handler=_setup_status,
        shutdown_handler=_shutdown,
        tactics_apply_handler=_service_apply_tactic,
        tactics_list_handler=lambda: service.call("list_custom_strategies").get("strategies") or [],
        runtime_command_handler=lambda payload: service.call("runtime_command", payload),
        directive_commit_handler=(
            (lambda packet: service.call("directive_commit", packet))
            if base_config.get("directive_confirm") is True
            else None
        ),
        live_state_provider=service.state_payload,
        map_geometry_provider=service.map_geometry,
        live_flow_provider=service.flow_payload,
        live_history_provider=service.history_payload,
        live_projection_provider=service.projection_payload,
        apply_errors_provider=service.apply_errors,
    )
    app = create_app(providers)

    print(f"Live cockpit (service mode): http://127.0.0.1:{args.port}")
    logging.info("service mode started on port %s", args.port)
    if args.start_now:
        started = service.start_game(map_name=config.map_name, game_seconds=config.game_seconds)
        print(f"game start requested: {started}")
    else:
        print("No game running yet. Start one from the cockpit or with:")
        print(
            f'  curl -X POST http://127.0.0.1:{args.port}/api/game/start -H "Content-Type: application/json" '
            '-d "{\\"map_name\\": \\"auto\\"}"'
        )

    if not args.no_browser:
        threading.Thread(target=_open_browser, args=(args.port,), daemon=True, name="auto-open-browser").start()
    if overlay:
        subprocess.Popen([sys.executable, str(ROOT / "tools" / "hud_overlay.py"), "--port", str(args.port)])

    # The API owns the main thread in service mode; the game no longer blocks it.
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    finally:
        service.stop_game()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--game-seconds", type=int, default=None)
    parser.add_argument("--overlay", action="store_true")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--map", default=None)
    parser.add_argument("--race", default=None)
    parser.add_argument("--opponent-race", default=None, choices=("terran", "protoss", "zerg", "random"))
    parser.add_argument(
        "--difficulty",
        default=None,
        help="computer difficulty: veryeasy / easy / medium (=normal) / hard / veryhard / cheat*",
    )
    parser.add_argument("--strategy-instance", default=None)
    parser.add_argument("--group-id", default=None)
    parser.add_argument("--group-type-ref", default=None)
    parser.add_argument("--strategy-ref", default=None)
    parser.add_argument("--macro", action="store_true", help="enable minimal auto macro at startup (default off)")
    parser.add_argument("--no-macro", action="store_true", help="disable minimal auto macro")
    parser.add_argument("--macro-interval", type=float, default=None)
    parser.add_argument("--no-browser", action="store_true", help="do not auto-open the live cockpit")
    parser.add_argument(
        "--service",
        action="store_true",
        help="resident mode: keep the API alive and run each game in a child process (ADR-0034)",
    )
    parser.add_argument(
        "--start-now",
        action="store_true",
        help="service mode only: start a game immediately instead of waiting for /api/game/start",
    )
    parser.add_argument(
        "--directives",
        choices=("off", "preview", "confirm"),
        default=os.environ.get("SC2_DIRECTIVES", "off"),
        help="Terran directive ledger and review panel. Only confirm permits explicit ledger updates.",
    )
    args = parser.parse_args()

    saved = load_config()
    if saved.sc2_path:
        saved_path = Path(saved.sc2_path)
        if saved_path.exists() and (not os.environ.get("SC2PATH") or not Path(os.environ["SC2PATH"]).exists()):
            os.environ["SC2PATH"] = str(saved_path)

    from driver import probe_environment

    report = probe_environment()
    if not report["sc2_exists"]:
        print(
            f"[ERROR] 没有找到星际争霸 II：{report['sc2_path']}\n"
            "请先运行设置页 /setup 填写正确的 SC2 安装目录，或设置 SC2PATH 环境变量。\n"
            "也可以运行: python main.py check 查看环境。"
        )
        return

    # Explicit CLI arguments win, and whatever the player saved on /setup fills the
    # rest (ADR-0037). Before this, three saved fields were silently dropped here.
    startup = resolve_startup_settings(
        saved,
        race=args.race,
        group_type_ref=args.group_type_ref,
        strategy_ref=args.strategy_ref,
        macro=args.macro,
        no_macro=args.no_macro,
        macro_interval=args.macro_interval,
        game_seconds=args.game_seconds,
        overlay=args.overlay,
    )
    game_seconds = startup.game_seconds  # None = no auto-stop, normal play
    map_name = args.map if args.map is not None else "auto"
    race = startup.race
    strategy_instance = args.strategy_instance if args.strategy_instance is not None else "main"
    group_id = args.group_id if args.group_id is not None else "main_group"
    group_type_ref = startup.group_type_ref
    strategy_ref = startup.strategy_ref
    macro_enabled = startup.macro_enabled
    macro_interval = startup.macro_interval
    overlay = startup.overlay

    directives = args.directives if race == "terran" else "off"
    config = LivePipelineConfig(
        execution_receipts=directives in ("preview", "confirm"),
        directive_shadow=directives in ("preview", "confirm"),
        directive_confirm=directives == "confirm",
        map_name=map_name,
        game_seconds=game_seconds,
        race=race,
        opponent_race=args.opponent_race or "zerg",
        difficulty=args.difficulty or "easy",
        strategy_instance_id=strategy_instance,
        group_id=group_id,
        group_type_ref=group_type_ref,
        strategy_ref=strategy_ref,
        macro_enabled=macro_enabled,
        macro_interval=macro_interval,
    )
    pipeline = LivePipeline(config=config)

    if args.service:
        _run_service_mode(args, config, overlay=overlay)
        return

    def _apply_tactic(strategy: dict[str, Any], instance_id: str, group_id: str) -> dict[str, Any]:
        from flow.schemas import StrategySpec

        try:
            spec = StrategySpec.model_validate(strategy)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        return pipeline.apply_strategy(spec, instance_id=instance_id, group_id=group_id)

    # The API only needs apply_patch; hand it the pipeline so patches take the pipeline
    # lock instead of mutating the assembly from the HTTP thread.
    providers = LiveProviders(
        flow_editor=pipeline,
        default_instance_id=config.strategy_instance_id,
        default_group_id=config.group_id,
        direct_command_handler=pipeline.submit_direct_command,
        macro_handler=pipeline.set_macro_enabled,
        macro_status_handler=pipeline.macro_status,
        overlay_opener=_open_overlay,
        setup_status_handler=_setup_status,
        shutdown_handler=_shutdown,
        tactics_apply_handler=_apply_tactic,
        tactics_list_handler=pipeline.list_custom_strategies,
        runtime_command_handler=pipeline.runtime_handler,
        directive_commit_handler=(
            (lambda packet: accept_review(pipeline, packet)) if config.directive_confirm else None
        ),
        live_state_provider=pipeline.state_provider,
        map_geometry_provider=pipeline.map_geometry_provider,
        live_flow_provider=pipeline.flow_provider,
        live_history_provider=pipeline.history_provider,
        live_projection_provider=pipeline.projection_provider,
        apply_errors_provider=pipeline.apply_errors_provider,
        result_provider=pipeline.result_provider,
    )
    app = create_app(providers)

    server = threading.Thread(
        target=lambda: uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning"),
        daemon=True,
    )
    server.start()
    time.sleep(1.5)
    print(f"Live cockpit: http://127.0.0.1:{args.port}")
    logging.info("Live cockpit started on port %s", args.port)
    print(f"Starting real SC2 game for {game_seconds} game seconds...")
    logging.info("Starting real SC2 game for %s seconds", game_seconds)

    if overlay:
        subprocess.Popen([sys.executable, str(ROOT / "tools" / "hud_overlay.py"), "--port", str(args.port)])

    if not args.no_browser:
        threading.Thread(
            target=_open_browser,
            args=(args.port,),
            daemon=True,
            name="auto-open-browser",
        ).start()

    port = RealSc2GamePort(
        map_name=config.map_name,
        sink=pipeline.on_raw_state,
        game_time_limit=config.game_seconds,
        race=config.race,
        opponent_race=config.opponent_race,
        difficulty=config.difficulty,
        realtime=False,
    )
    pipeline.port = port
    print(f"Opponent: {config.opponent_race} computer on {config.difficulty} difficulty")
    try:
        port.start()
        # Whether we won is the one thing a match is played to find out; say it out loud
        # and publish it, instead of discarding run_game's return value as before.
        if port.last_result:
            print(f"[RESULT] {port.last_result}")
            logging.info("game result: %s", port.last_result)
    except Exception as exc:
        print(f"[ERROR] 游戏启动失败: {exc}")
        logging.exception("game start failed")
        # Publish the failure so the cockpit can say so; see _failed_state_payload.
        failure = _failed_state_payload(f"游戏启动失败: {exc}")
        providers.live_state_provider = lambda: failure
    finally:
        print("Server stays up; Ctrl+C to exit.")
        logging.info("Server stays up after game attempt")
        while True:
            time.sleep(1)


if __name__ == "__main__":
    main()
