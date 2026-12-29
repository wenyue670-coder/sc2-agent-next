"""An external client belongs to its launcher, including after an SDK host game ends."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = r"""
import asyncio,json,sys
from sc2.client import Client
from sc2.data import Status,Result,Race
from sc2.player import Bot
from sc2.bot_ai import BotAI
import sc2.main as main
from driver.external_sc2 import install
wire=[];native={'alive':True,'connections':0}
class FakeClient(Client):
    def __init__(self,status=Status.launched):
        self._status=status;self._game_result={1:Result.Tie};self._player_id=1;self.save_replay_path=None
    async def _execute(self,**kwargs):
        wire.extend(kwargs)
        if 'quit' in kwargs:native['alive']=False;self._status=Status.quit
        if 'leave_game' in kwargs:self._status=Status.launched
        return object()
mode=sys.argv[1]
if mode!='owned':install(50321)
if mode=='host_twice':
    class Server:
        def __init__(self,**kwargs):self._ws=object()
        async def __aenter__(self):
            assert native['alive'],'first host game shut down the externally owned client'
            native['connections']+=1
            return self
        async def __aexit__(self,*args):return None
        async def ping(self):return None
    async def setup(*args):return FakeClient()
    async def play(player,client,*args):client._status=Status.ended;return Result.Tie
    main.SC2Process=Server;main._setup_host_game=setup;main._play_game=play
    async def hosts():
        for _ in range(2):
            result=await main._host_game(map_settings=object(),players=[Bot(Race.Terran,BotAI())],realtime=False)
            assert result==Result.Tie
    asyncio.run(hosts())
    assert native['alive'] and native['connections']==2
    assert wire==['leave_game','leave_game'],wire
else:
    client=FakeClient(getattr(Status,sys.argv[2]));asyncio.run(client.quit())
print(json.dumps({'wire':wire,'native':native}))
"""


def run(mode: str, status: str = "launched") -> dict:
    result = subprocess.run(
        [sys.executable, "-B", "-c", SCRIPT, mode, status], cwd=ROOT, capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr
    import json

    return json.loads(result.stdout)


def test_ordinary_owned_client_still_sends_native_quit() -> None:
    data = run("owned")
    assert data["wire"] == ["quit"] and not data["native"]["alive"]


@pytest.mark.parametrize("status", ["launched", "in_game", "ended", "quit"])
def test_external_quit_only_leaves_an_active_game(status: str) -> None:
    data = run("external", status)
    assert data["native"]["alive"]
    assert data["wire"] == (["leave_game"] if status in {"in_game", "ended"} else [])


def test_two_real_sdk_host_lifecycles_share_the_external_native_client() -> None:
    run("host_twice")
