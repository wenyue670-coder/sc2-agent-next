"""Independent, scope-preserving verification. A completed action can be shown before its peers."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

from agent.action_slots import ACTION_SYSTEM
from agent.directive_parser import ACTIONS, interpret, no_preview
from api.preview_workers import Superseded


def label(raw):
    if not isinstance(raw, str) or len(raw) > 90:
        return None
    if raw.strip() in ACTIONS:
        return raw.strip()
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], str) and data[0] in ACTIONS:
        return data[0]
    return None


def outcome(row, parts, *, final):
    confirmed = [p.op for p in parts if p.op is not None]
    unverified = [p.team for p in parts if not p.op]
    if not unverified:
        return interpret(row, confirmed)
    if not confirmed:
        return no_preview("请说明待核对的动作。")
    view = interpret(row, confirmed)
    if view["status"] != "review":
        return no_preview("已识别任务的作用范围仍需核对。")
    view["preserve"] = [v for v in view["preserve"] if v not in unverified]
    view["status"] = "clarify" if final else "partial"
    if final:
        view["issues"] = ["请补充说明" + "、".join(unverified) + "的任务。已核对部分保留在预览里。"]
    return view


class Independent:
    def __init__(self, client, parts, publish):
        self.client = client
        self.parts = list(parts)
        self.publish = publish

    def record(self, index, raw):
        p = self.parts[index]
        op = label(raw)
        if op:
            self.parts[index] = replace(p, op=["temp", p.team, op, p.duration])
        self.publish(tuple(self.parts), index, op is not None)

    async def complete_directive_async(self, _prompt, _system):
        permit = asyncio.Semaphore(2)

        async def solve(i, part):
            async with permit:
                prompt = json.dumps([part.text], ensure_ascii=False, separators=(",", ":"))
                try:
                    raw = await self.client.complete_directive_async(prompt, ACTION_SYSTEM)
                except (Superseded, asyncio.CancelledError):
                    raise
                except Exception:
                    raw = None
                self.record(i, raw)

        await asyncio.gather(*(solve(i, p) for i, p in enumerate(self.parts) if not p.op))
        return tuple(self.parts)

    def request(self, signal, remaining):
        if hasattr(self.client, "complete_directive_async"):
            return signal.request(self, "", "", remaining())
        # Synchronous providers are supported without starting uncancellable extra threads.
        for i, p in enumerate(self.parts):
            if p.op:
                continue
            try:
                prompt = json.dumps([p.text], ensure_ascii=False, separators=(",", ":"))
                raw = signal.request(self.client, prompt, ACTION_SYSTEM, remaining())
            except Superseded:
                raise
            except Exception:
                raw = None
            self.record(i, raw)
        return tuple(self.parts)
