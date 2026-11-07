"""A thread-safe request-rate limiter. One instance (`PROCESS_LIMITER`) is shared by every LLM call in the process, whichever run or thread makes it, so the
requests-per-minute setting (AGENTS_LLM_RPM) holds for the whole service and not per run."""
from __future__ import annotations

import threading
import time
from typing import Callable


class RateLimiter:
    """Hands out request slots at least 60 / rpm seconds apart. A caller reserves its slot under the lock (so concurrent callers queue in order) and then
    sleeps, outside the lock, until the slot arrives. The first call is immediate. `rpm` is read at each call, so a settings change takes effect at once."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._next_slot: float | None = None
        self.waits = 0                        # how many acquisitions had to wait (observability / tests)

    def acquire(self, rpm: float) -> float:
        """Block until a slot is free -> seconds waited."""
        if rpm <= 0:
            raise ValueError("rpm must be greater than 0")
        spacing = 60.0 / rpm
        with self._lock:
            now = self._clock()
            slot = now if self._next_slot is None else max(now, self._next_slot)
            self._next_slot = slot + spacing
            wait = slot - now
            if wait > 0:
                self.waits += 1
        if wait > 0:
            self._sleep(wait)
        return max(wait, 0.0)


PROCESS_LIMITER = RateLimiter()
