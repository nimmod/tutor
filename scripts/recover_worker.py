from __future__ import annotations

import argparse
import asyncio
import logging

from app.config import load_settings
from app.db import Database
from app import store

logger = logging.getLogger("recover_worker")


async def run_loop(older_than_seconds: int, interval_seconds: int, once: bool) -> int:
    settings = load_settings()
    db = Database(settings.database_url)
    await db.connect()
    logger.info("Connected to database")

    try:
        if once:
            count = await store.recover_stuck_sessions(
                db.require_pool(),
                older_than_seconds=older_than_seconds,
            )
            logger.info("Recovered sessions: %d", count)
            return count

        while True:
            count = await store.recover_stuck_sessions(
                db.require_pool(),
                older_than_seconds=older_than_seconds,
            )
            logger.info("Recovered sessions: %d", count)
            await asyncio.sleep(interval_seconds)
    finally:
        await db.disconnect()


def main() -> int:
    parser = argparse.ArgumentParser(description="Periodic recovery worker for stuck EVALUATING sessions")
    parser.add_argument("--older-than-seconds", type=int, default=120)
    parser.add_argument("--interval-seconds", type=int, default=30)
    parser.add_argument("--once", action="store_true", help="Run one recovery pass and exit")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        asyncio.run(
            run_loop(
                older_than_seconds=max(0, args.older_than_seconds),
                interval_seconds=max(1, args.interval_seconds),
                once=args.once,
            )
        )
    except KeyboardInterrupt:
        logger.info("Recovery worker stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
