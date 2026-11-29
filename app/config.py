"""Configuration for the Tribal Wars loot tracker."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("TW_DATA_DIR", str(ROOT / "data")))
STATIC_DIR = Path(__file__).resolve().parent / "static"

# Shared secret for the external daily trigger (GitHub Actions).
# If empty, the /api/cron/refresh endpoint is disabled.
CRON_TOKEN = os.getenv("REFRESH_TOKEN", "")

# World / server
WORLD = os.getenv("TW_WORLD", "en159")
BASE_URL = f"https://{WORLD}.tribalwars.net"

# The two public rankings we track.
METRICS = {
    "loot_res": "Resources plundered",
    "scavenge": "Resources gathered",
}

# How often the background collector polls the leaderboards (hours).
POLL_INTERVAL_HOURS = float(os.getenv("POLL_INTERVAL_HOURS", "24"))

# Delay between page requests, in seconds. Be polite to InnoGames.
REQUEST_DELAY = float(os.getenv("REQUEST_DELAY", "0.6"))

# Safety cap for leaderboard pagination (25 rows per page).
MAX_PAGES = int(os.getenv("MAX_PAGES", "400"))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36 TW-Loot-Tracker/1.0"
)
