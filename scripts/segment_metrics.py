from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta

from app.config import load_settings
from app.db import Database


async def _run(since_hours: int) -> list[dict]:
    settings = load_settings()
    db = Database(settings.database_url)
    await db.connect()
    try:
        pool = db.require_pool()
        window_start = datetime.now(UTC) - timedelta(hours=max(1, since_hours))
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT
                    COALESCE(NULLIF(age_band_snapshot, ''), 'unknown') AS age_band,
                    COALESCE(NULLIF(ability_level_snapshot, ''), 'unknown') AS ability_level,
                    COUNT(*)::int AS turns,
                    COALESCE(AVG(correctness_score), 0)::float AS avg_correctness,
                    COALESCE(AVG(format_adherence_score), 0)::float AS avg_format_adherence,
                    COALESCE(AVG(confidence_score), 0)::float AS avg_confidence,
                    COUNT(*) FILTER (WHERE downshift_recommended = TRUE)::int AS downshift_turns
                FROM attempts
                WHERE created_at >= $1
                GROUP BY age_band, ability_level
                ORDER BY age_band ASC, ability_level ASC
                """,
                window_start,
            )
        return [dict(row) for row in rows]
    finally:
        await db.disconnect()


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize attempt metrics by age/ability segment")
    parser.add_argument(
        "--since-hours",
        type=int,
        default=168,
        help="Window size in hours (default: 168)",
    )
    args = parser.parse_args()

    rows = asyncio.run(_run(args.since_hours))
    if not rows:
        print("No attempts in window.")
        return 0

    print(f"Segment metrics (since_hours={max(1, args.since_hours)}):")
    for row in rows:
        print(
            "  "
            f"age_band={row['age_band']}, ability_level={row['ability_level']}, "
            f"turns={row['turns']}, avg_correctness={row['avg_correctness']:.3f}, "
            f"avg_format={row['avg_format_adherence']:.3f}, avg_confidence={row['avg_confidence']:.3f}, "
            f"downshift_turns={row['downshift_turns']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
