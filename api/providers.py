"""The live cockpit's injected dependencies, in one explicit container (ADR-0025).

These used to be module-level globals mutated by set_* functions on api/app.py: a service
locator with no single place to look, and two apps in one process silently shared it. This
container holds the external providers; `api.app.AppDeps` composes it with the per-app
router/planning/session state so two create_app() instances share nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

StateProvider = Callable[[], dict[str, Any] | None]


@dataclass(slots=True)
class LiveProviders:
    """Everything the API routes need that is not the router or the session controller."""

    live_state_provider: StateProvider | None = None
    live_game_service: Any = None
    live_flow_provider: StateProvider | None = None
    live_history_provider: StateProvider | None = None
    live_projection_provider: StateProvider | None = None
    flow_editor: Any = None
    setup_status_handler: Callable[[], dict[str, Any]] | None = None
    map_geometry_provider: StateProvider | None = None
    result_provider: Callable[[], str | None] | None = None
    apply_errors_provider: Callable[[], list[dict[str, Any]]] | None = None
    shutdown_handler: Callable[[], None] | None = None
    tactics_apply_handler: Callable[[dict[str, Any], str, str], dict[str, Any]] | None = None
    tactics_list_handler: Callable[[], list[dict[str, Any]]] | None = None
    overlay_opener: Callable[[int, bool], dict[str, Any]] | None = None
    macro_handler: Callable[[bool], dict[str, Any]] | None = None
    macro_status_handler: Callable[[], dict[str, Any]] | None = None
    direct_command_handler: Callable[[list[str], str, Any], dict[str, Any]] | None = None
    runtime_command_handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    # Applied to the per-app IntentRouter when create_app() builds its AppDeps.
    default_instance_id: str | None = None
    default_group_id: str | None = None
    directive_commit_handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None


# The instance the module-level set_* functions write to, and the one create_app() uses when
# called without arguments (which is how uvicorn api.app:app loads it).
DEFAULT = LiveProviders()
