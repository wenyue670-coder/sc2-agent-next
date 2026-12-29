"""One bounded RGB mailbox per local cockpit, shared only with its spawned child."""

import ctypes
import logging
import multiprocessing
import struct
import time
from functools import partial

from fastapi import Request, Response
from pydantic import BaseModel, Field

LOG = logging.getLogger(__name__)
WIDTH, HEIGHT, MINI = 960, 540, 320
# All fields little-endian. The raw payload is two tightly packed RGB24 planes.
HEADER = struct.Struct("<6I")
CAPACITY = HEADER.size + 3 * (WIDTH * HEIGHT + MINI * MINI)


class Camera(BaseModel):
    x: int = Field(ge=0, lt=MINI, strict=True)
    y: int = Field(ge=0, lt=MINI, strict=True)


class Mailbox:
    def __init__(self):
        ctx = multiprocessing.get_context("spawn")
        self.frame = ctx.RawArray(ctypes.c_ubyte, CAPACITY)
        self.sid = ctx.RawArray(ctypes.c_char, 64)
        self.lock = ctx.Lock()
        self.point = ctx.RawArray(ctypes.c_int, [-1, -1])
        self.size = ctx.RawValue(ctypes.c_int, 0)
        self.stamp = ctx.RawValue(ctypes.c_double, 0)

    def publish(self, sid, serial, obs):
        screen, mini = obs.render_data.map, obs.render_data.minimap
        planes = []
        for im, width, height in ((screen, WIDTH, HEIGHT), (mini, MINI, MINI)):
            w, h = im.size.x, im.size.y
            if im.bits_per_pixel != 24 or not (0 < w <= width and 0 < h <= height):
                return
            data = im.data
            if len(data) != w * h * 3:
                return
            planes.append(data)
        if not self.lock.acquire(False):  # Browser backpressure must never stall the match.
            return
        try:
            if self.sid.value != sid:
                self.point[0] = -1
            self.sid.value = sid
            frame = memoryview(self.frame).cast("B")
            HEADER.pack_into(frame, 0, serial, obs.game_loop, screen.size.x, screen.size.y, mini.size.x, mini.size.y)
            offset = HEADER.size
            for data in planes:
                frame[offset : offset + len(data)] = data
                offset += len(data)
            self.size.value = offset
            self.stamp.value = time.monotonic()
            if self.point[0] >= 0:
                point = tuple(self.point)
                self.point[0] = -1
                return point
        finally:
            self.lock.release()

    def read(self, session, since=0, camera=None):
        if not self.lock.acquire(timeout=0.025):
            return None
        try:
            if not self.size.value or self.sid.value != session.encode() or time.monotonic() - self.stamp.value > 3:
                return None
            serial, _, _, _, mw, mh = HEADER.unpack_from(self.frame)
            if camera is not None:
                if camera.x >= mw or camera.y >= mh:
                    return None
                self.point[:] = [camera.x, camera.y]
                return True
            if serial != since:
                return memoryview(self.frame).cast("B")[: self.size.value].tobytes()
        finally:
            self.lock.release()


def attach(client, sid, box):
    original = client._execute
    next_frame = 0.0
    serial = 0

    async def execute(self, **request):
        nonlocal next_frame, serial
        if "join_game" in request:
            opts = request["join_game"].options.render
            opts.resolution.x, opts.resolution.y = WIDTH, HEIGHT
            opts.minimap_resolution.x = opts.minimap_resolution.y = MINI
        response = await original(self, **request)
        if "observation" in request and time.monotonic() >= next_frame:
            next_frame = time.monotonic() + 0.14
            try:
                obs = response.observation.observation
                if obs.HasField("render_data"):
                    serial += 1
                    point = box.publish(sid, serial, obs)
                    if point:
                        from sc2.position import Point2

                        await self.move_camera_spatial(Point2(point))
            except Exception:
                LOG.warning("Native view unavailable, continuing in tactical view", exc_info=True)
                next_frame = time.monotonic() + 5
        return response

    client._execute = execute
    return original


def game_with_stream(box, config, *args):
    # Spawn imports a clean game_service, so this delegates to the original entry.
    from sc2.client import Client

    from core.game_service import run_game_child

    original = attach(Client, config["_session_id"].encode(), box)
    try:
        run_game_child(config, *args)
    finally:
        Client._execute = original


def install_routes(app, service, box):
    def current(sid):
        return bool(sid and service and service.session_id == sid and service.running)

    @app.get("/api/native/frame", include_in_schema=False)
    def frame(request: Request, since: int = 0):
        sid = request.headers.get("X-SC2-Session")
        data = box.read(sid, since) if current(sid) else None
        if not data or not current(sid):
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        return Response(data, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    @app.post("/api/native/camera", include_in_schema=False)
    def camera(request: Request, point: Camera):
        sid = request.headers.get("X-SC2-Session")
        ok = current(sid) and box.read(sid, camera=point) is True
        return {"ok": ok}


def start():
    import run
    from core import game_service

    box = Mailbox()
    factory, child = run.create_app, game_service.run_game_child

    def create(providers, **kwargs):
        app = factory(providers, **kwargs)
        install_routes(app, providers.live_game_service, box)
        return app

    run.create_app = create
    game_service.run_game_child = partial(game_with_stream, box)
    try:
        run.main()
    finally:
        run.create_app, game_service.run_game_child = factory, child
