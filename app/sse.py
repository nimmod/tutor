from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import AsyncIterator


class SSEBroker:
    def __init__(self) -> None:
        self._gate = asyncio.Lock()
        self._subscribers: dict[str, set[asyncio.Queue[str]]] = {}

    async def publish(self, session_id: str, event: str, data: object) -> None:
        payload = self._format_event(event, data)
        async with self._gate:
            queues = list(self._subscribers.get(session_id, set()))
        for queue in queues:
            await queue.put(payload)

    @asynccontextmanager
    async def subscribe(self, session_id: str) -> AsyncIterator[asyncio.Queue[str]]:
        queue: asyncio.Queue[str] = asyncio.Queue()
        async with self._gate:
            self._subscribers.setdefault(session_id, set()).add(queue)
        try:
            yield queue
        finally:
            async with self._gate:
                subscribers = self._subscribers.get(session_id)
                if subscribers is not None:
                    subscribers.discard(queue)
                    if not subscribers:
                        self._subscribers.pop(session_id, None)

    @staticmethod
    def _format_event(event: str, data: object) -> str:
        if isinstance(data, str):
            body = data
        else:
            body = json.dumps(data)

        body = body.replace("\r\n", "\n").replace("\r", "\n")
        data_lines = body.split("\n")
        framed = "\n".join(f"data: {line}" for line in data_lines)
        return f"event: {event}\n{framed}\n\n"
