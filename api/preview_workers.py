"""Two in-flight transports at most. Retire previous turns without waiting for I/O."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from threading import Lock, Thread


class Superseded(Exception):
    """Already discarded. Do not publish even a failure for this turn."""


class Cancellation:
    """Attach cancellation to the actual asyncio HTTP task, including a race before registration."""

    def __init__(self):
        self.lock = Lock()
        self.stopped = False
        self.task = None

    def cancel(self):
        with self.lock:
            if self.stopped:
                return
            self.stopped = True
            task = self.task
            if task is not None:
                # Never close another thread's socket synchronously on the API thread.
                task.get_loop().call_soon_threadsafe(task.cancel)

    async def _invoke(self, complete, prompt, system, budget):
        with self.lock:
            if self.stopped:
                raise Superseded
            self.task = asyncio.current_task()
        try:
            async with asyncio.timeout(budget):
                return await complete(prompt, system)
        finally:
            with self.lock:
                self.task = None

    def request(self, client, prompt, system, budget):
        with self.lock:
            if self.stopped or budget <= 0:
                raise Superseded
        if hasattr(client, "complete_directive_async"):
            try:
                value = asyncio.run(self._invoke(client.complete_directive_async, prompt, system, budget))
            except asyncio.CancelledError as exc:
                raise Superseded from exc
        elif hasattr(client, "complete_directive"):
            value = client.complete_directive(prompt, system)
        else:
            value = client.complete(system + "\n" + prompt)
        # Older custom synchronous clients cannot be forcibly interrupted.
        with self.lock:
            if self.stopped:
                raise Superseded
        return value


class LatestWorkers:
    """A slot is freed only after the underlying transport exits."""

    def __init__(self):
        self.lock = Lock()
        self.running: set[Cancellation] = set()
        self.pending: Callable[[Cancellation], None] | None = None

    @property
    def active(self):
        return len(self.running)

    def clear_pending(self):
        with self.lock:
            self.pending = None
            for signal in self.running:
                signal.cancel()

    def submit(self, run: Callable[[Cancellation], None]):
        with self.lock:
            if self.active >= 2:
                self.pending = run
                return
            signal = Cancellation()
            self.running.add(signal)
            try:
                Thread(target=self._work, args=(run, signal), daemon=True, name="directive-preview").start()
            except RuntimeError:
                self.running.remove(signal)
                raise

    def _work(self, run, signal):
        while True:
            try:
                run(signal)
            except Superseded:
                pass
            except Exception:
                logging.getLogger(__name__).warning("Preview task failed closed")
            with self.lock:
                self.running.remove(signal)
                if self.pending is None:
                    return
                run, self.pending = self.pending, None
                signal = Cancellation()
                self.running.add(signal)
