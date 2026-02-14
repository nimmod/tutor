import pytest

from app.lock import SessionTurnLock


@pytest.mark.asyncio
async def test_lock_prevents_overlap() -> None:
    lock = SessionTurnLock()
    session_id = "s1"

    first = await lock.try_acquire(session_id)
    second = await lock.try_acquire(session_id)

    assert first is True
    assert second is False

    await lock.release(session_id)
    third = await lock.try_acquire(session_id)
    assert third is True
