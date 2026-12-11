import asyncio
import json
from collections import deque
from datetime import datetime, timezone
from typing import Any


class EventBus:
    """In-memory async pub/sub broadcaster with Last-Event-ID replay for SSE clients."""

    def __init__(self, history_size: int = 50) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._history: deque[tuple[int, str]] = deque(maxlen=history_size)
        self._counter: int = 0
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _format_sse(self, event_id: int, event_type: str, payload: dict[str, Any]) -> str:
        body = {
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
        return f"id: {event_id}\nevent: {event_type}\ndata: {json.dumps(body)}\n\n"

    def _dispatch(self, event_type: str, payload: dict[str, Any]) -> None:
        self._counter += 1
        frame = self._format_sse(self._counter, event_type, payload)
        self._history.append((self._counter, frame))

        stale: list[asyncio.Queue] = []
        for queue in self._subscribers:
            try:
                queue.put_nowait(frame)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    async def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        self._dispatch(event_type, payload)

    def publish_sync(self, event_type: str, payload: dict[str, Any]) -> None:
        """Safe publisher callable from synchronous FastAPI routes."""
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._dispatch, event_type, payload)
        else:
            self._dispatch(event_type, payload)

    def subscribe(self, last_event_id: int | None = None) -> asyncio.Queue:
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            pass

        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        if last_event_id is not None:
            for evt_id, frame in self._history:
                if evt_id > last_event_id:
                    try:
                        queue.put_nowait(frame)
                    except asyncio.QueueFull:
                        break

        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)


event_bus = EventBus()