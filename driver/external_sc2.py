"""Connect-only adapter for a client owned by the external PowerShell launcher.

This process neither starts nor stops the native client. SC2_EXTERNAL_PORT is
inherited by resident-service game children; the owning launcher handles cleanup.
"""

from __future__ import annotations

from typing import Any

import sc2.sc2process as sp


class _ExistingProcess:
    """Stand-in for subprocess.Popen: the process was started by the caller."""

    def poll(self) -> None:
        return None

    def kill(self) -> None:
        return None

    def terminate(self) -> None:
        return None

    def wait(self, timeout: float | None = None) -> int:
        return 0


def install(port: int) -> None:
    """Patch SC2Process so it connects to the caller's SC2 instead of launching one."""
    if not 1 <= port <= 65535:
        raise ValueError("SC2_EXTERNAL_PORT must be between 1 and 65535")
    if getattr(sp.SC2Process, "_sc2_agent_external_port", None) == port:
        return
    if getattr(sp.SC2Process, "_sc2_agent_external_port", None) is not None:
        raise ValueError("SC2_EXTERNAL_PORT cannot change within one game process")
    from sc2.client import Client
    from sc2.data import Status

    async def leave_external_game(self: Any) -> None:
        # The SDK calls quit after each host game. Only the external launcher owns
        # this native client's lifetime; leave the game, keeping its listener alive.
        if self._status in (Status.in_game, Status.ended):
            await self.leave()

    Client.quit = leave_external_game
    original_init = sp.SC2Process.__init__

    def patched_init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["port"] = port
        original_init(self, *args, **kwargs)

    def no_launch(self: Any) -> _ExistingProcess:
        return _ExistingProcess()

    def no_clean(self: Any, verbose: bool = True) -> None:
        return None

    sp.SC2Process.__init__ = patched_init  # type: ignore[method-assign]
    sp.SC2Process._launch = no_launch  # type: ignore[method-assign]
    sp.SC2Process._clean = no_clean  # type: ignore[method-assign]
    sp.SC2Process._sc2_agent_external_port = port
