"""Work of the service that goes on by itself, each kind one at a time."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

LOGGER = logging.getLogger("media_server.transfer")


class Jobs:
    def __init__(self) -> None:
        self.running: dict[str, asyncio.Task[Any]] = {}

    def start(self, name: str, work: Callable[[], Any], **told: Any) -> asyncio.Task[Any] | None:
        """Run it in a thread of its own; None when one of that name is at it already. A failure goes to the log with what was ``told``."""
        if name in self.running and not self.running[name].done():
            return None

        def finished(task: asyncio.Task[Any]) -> None:
            if self.running.get(name) is task:
                del self.running[name]
            if not task.cancelled() and (error := task.exception()) is not None:
                event = name.partition(":")[0].replace("-", "_")
                LOGGER.error(f"{event.replace('_', ' ')} failed", extra={"event": f"{event}_failed", "error": str(error), **told})

        task = self.running[name] = asyncio.create_task(asyncio.to_thread(work), name=name)
        task.add_done_callback(finished)
        return task
