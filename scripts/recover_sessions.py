from __future__ import annotations

import argparse
import asyncio

from app.config import load_settings
from app.db import Database
from app import store


async def _run(older_than_seconds: int) -> int:
    settings = load_settings()
    db = Database(settings.database_url)
    await db.connect()
    try:
        count = await store.recover_stuck_sessions(
            db.require_pool(),
            older_than_seconds=older_than_seconds,
        )
    finally:
        await db.disconnect()
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Recover stale EVALUATING sessions")
    parser.add_argument(
        "--older-than-seconds",
        type=int,
        default=120,
        help="Only recover sessions stuck in EVALUATING longer than this threshold",
    )
    args = parser.parse_args()

    count = asyncio.run(_run(args.older_than_seconds))
    print(f"Recovered sessions: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
