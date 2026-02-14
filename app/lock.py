from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager


class SessionTurnLock:
    """Single-process guard against overlapping turns per session."""

    def __init__(self) -> None:
        self._gate = asyncio.Lock()
        self._active_sessions: set[str] = set()

    async def try_acquire(self, session_id: str) -> bool:
        async with self._gate:
            if session_id in self._active_sessions:
                return False
            self._active_sessions.add(session_id)
            return True

    async def release(self, session_id: str) -> None:
        async with self._gate:
            self._active_sessions.discard(session_id)

    @asynccontextmanager
    async def hold(self, session_id: str):
        acquired = await self.try_acquire(session_id)
        try:
            yield acquired
        finally:
            if acquired:
                await self.release(session_id)
