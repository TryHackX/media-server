"""Downloads that leave room on the line for whoever is watching."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field


@dataclass(slots=True)
class Line:
    """The way out of the house, as far as the slowed downloads share it: when it is free for the next piece."""

    # Whether anybody is watching or listening right now; then downloads keep to a half of what they may.
    watched: Callable[[], bool]
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    free_at: float = field(default=0.0)

    def pace(self, rate: tuple[int, int]) -> Callable[[int], Awaitable[None]] | None:
        """What one download awaits after each piece it sent, by its bytes. ``rate`` is bytes a second for it alone and for all together, zero for no limit."""
        alone, together = rate
        if not alone and not together:
            return None
        own_free_at = 0.0

        async def wait(sent: int) -> None:
            nonlocal own_free_at
            now = self.clock()
            cost = sent * (2 if self.watched() else 1)
            until = now
            if alone:
                own_free_at = max(own_free_at, now) + cost / alone
                until = own_free_at
            if together:
                self.free_at = max(self.free_at, now) + cost / together
                until = max(until, self.free_at)
            await self.sleep(until - now)

        return wait
