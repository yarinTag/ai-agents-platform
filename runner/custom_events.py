"""Bounded one-shot decoder for untrusted process stdout. No broker operations."""
import json
import asyncio
import math
import time
from typing import Literal

from pydantic import Field, TypeAdapter
from governance.sandbox_profile import FrozenContract


class Ready(FrozenContract):
    type: Literal['ready']
    protocol: Literal['agents.events.v1']


class Progress(FrozenContract):
    type: Literal['progress']
    percent: int = Field(ge=0, le=100)


class Usage(FrozenContract):
    type: Literal['usage']
    cpu_ms: int = Field(ge=0, le=10**9)
    peak_memory_mib: int = Field(ge=0, le=8192)


class Result(FrozenContract):
    type: Literal['result']
    status: Literal['completed', 'blocked', 'failed']
    text: str = Field(min_length=1, max_length=8192)


_EVENT = TypeAdapter(Ready | Progress | Usage | Result)


def _object(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError('Duplicate event field.')
    return dict(pairs)


class EngineEvents:
    """Call check even on idle streams. Only finish may publish a result."""
    def __init__(self, *, current, deadline):
        if type(deadline) not in (float, int) or not math.isfinite(deadline) or not callable(current):
            raise ValueError('Current authority and a finite monotonic deadline required.')
        self.current = current
        self.deadline = deadline
        self.last = time.monotonic()
        self.window = []
        self.total = 0
        self.count = 0
        self.progress = -1
        self.usage = self.result = None
        self.closed = False

    def check(self):
        now = time.monotonic()
        if self.closed or now >= self.deadline or now - self.last >= 30 or self.current() is not True:
            self.closed = True
            raise ValueError('Engine stopped, stalled or no longer authorized.')
        return now

    def feed(self, line):
        now = self.check()
        self.closed = True
        self.window = [t for t in self.window if t > now - 1]
        if (self.result or type(line) is not bytes or not line.endswith(b'\n') or len(line) > 16384
                or b'\n' in line[:-1] or self.total + len(line) > 262144
                or self.count >= 512 or len(self.window) >= 16):
            raise ValueError('Invalid engine frame or event limit exceeded.')
        try:
            raw = json.loads(line.decode('utf-8'), object_pairs_hook=_object)
            event = _EVENT.validate_python(raw, strict=True)
        except (ValueError, RecursionError):
            raise ValueError('Malformed engine event.') from None
        if isinstance(event, Ready) != (self.count == 0):
            raise ValueError('Expected one initial ready event.')
        if isinstance(event, Progress):
            if self.usage or event.percent < self.progress:
                raise ValueError('Invalid progress sequence.')
            self.progress = event.percent
        if isinstance(event, Usage):
            if self.usage:
                raise ValueError('Duplicate usage.')
            self.usage = event
        if isinstance(event, Result):
            if not self.usage or not event.text.strip() or any(ord(c) < 32 and c not in '\n\t' for c in event.text):
                raise ValueError('Invalid terminal result.')
            self.result = event
        self.window.append(now)
        self.last = now
        self.count += 1
        self.total += len(line)
        self.closed = False
        return None if isinstance(event, Result) else event

    def finish(self, exit_code, *, terminated):
        self.check()
        self.closed = True
        if type(exit_code) is not int or exit_code != 0 or terminated is not True or not self.result:
            raise ValueError('Missing successful process termination or result.')
        return self.result


async def supervise(plan, stdout, *, current, wait_exit, verify_termination, request_stop):
    """Consume an already isolated Job. All callbacks are host-owned and bound to the plan."""
    from .models import validate_plan
    plan = validate_plan(plan)
    deadline = time.monotonic() + min(plan.deadline_at - time.time(), plan.profile.deadline_seconds)
    reader = EngineEvents(current=lambda: current(plan), deadline=deadline)

    async def wait_checked(operation):
        pending = asyncio.ensure_future(operation)
        try:
            while True:
                reader.check()
                done, _ = await asyncio.wait({pending}, timeout=min(1, max(0, deadline - time.monotonic())))
                if done:
                    return pending.result()
        finally:
            if not pending.done():
                pending.cancel()

    try:
        reader.check()
        while True:
            line = await wait_checked(stdout.readline())
            if line == b'':
                break
            reader.feed(line)
        code = await wait_checked(wait_exit(plan))
        terminated = await wait_checked(verify_termination(plan))
        return reader.finish(code, terminated=terminated)
    except BaseException:
        # Only the journal and independent monitor can confirm termination and release.
        await asyncio.shield(request_stop(plan))
        raise
