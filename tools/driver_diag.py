"""Diagnose whether SC2 can be launched and pinged by burnysc2."""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    os.environ["SC2PATH"] = probe_environment()["sc2_path"]


async def main() -> None:
    from sc2.sc2process import SC2Process

    print("launching SC2Process...")
    proc = SC2Process()
    try:
        controller = await asyncio.wait_for(proc.__aenter__(), timeout=180)
        print("SC2Process entered")
        await asyncio.wait_for(controller.ping(), timeout=20)
        print("ping OK")
        await proc.__aexit__(None, None, None)
    except TimeoutError:
        print("TIMEOUT: SC2 did not become ready in time")
        with contextlib.suppress(Exception):
            await proc.__aexit__(None, None, None)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}")
        with contextlib.suppress(Exception):
            await proc.__aexit__(None, None, None)


if __name__ == "__main__":
    asyncio.run(main())
