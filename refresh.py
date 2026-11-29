"""Run a single collection pass and exit. Useful for cron / Task Scheduler."""

from __future__ import annotations

import asyncio
import logging

from app import db, scraper


async def main() -> None:
    db.init_db()
    result = await scraper.run_refresh()
    print(result)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
