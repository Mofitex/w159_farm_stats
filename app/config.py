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

# InnoGames asks API users to fetch the public world data at most once per
# hour (the files are only regenerated hourly). This is a hard floor: no
# setting, endpoint or scheduler can start a collection sooner than this
# after the previous one *started* (successful or not).
MIN_REFRESH_SECONDS = 3600

# The "In a day" rankings are read once per UTC day, never before this time
# (UTC), so the game has finished processing the previous day. Manual or
# cron refreshes after that only update player.txt / ally.txt.
RANKINGS_HOUR_UTC = 0
RANKINGS_MINUTE_UTC = 10

# Delay between page requests, in seconds. Be polite to InnoGames.
REQUEST_DELAY = max(0.5, float(os.getenv("REQUEST_DELAY", "1.0")))

# Safety cap for leaderboard pagination (25 rows per page).
MAX_PAGES = int(os.getenv("MAX_PAGES", "400"))

# Let anonymous visitors press "Refresh now". Even when enabled it obeys the
# MIN_REFRESH_SECONDS floor, so it can never trigger more than one
# collection per hour.
ALLOW_PUBLIC_REFRESH = os.getenv("ALLOW_PUBLIC_REFRESH", "1").lower() in {"1", "true", "yes"}

# Identify the tool honestly instead of pretending to be a browser. Set
# TW_CONTACT to a URL or forum nick so InnoGames can reach you if needed.
_CONTACT = os.getenv("TW_CONTACT", "").strip()
USER_AGENT = "TW-Loot-Tracker/1.1 (public world data; hourly max" + (
    f"; +{_CONTACT})" if _CONTACT else ")"
)

# Expose FastAPI's interactive docs (/docs, /openapi.json). Off in production.
ENABLE_DOCS = os.getenv("ENABLE_DOCS", "0").lower() in {"1", "true", "yes"}
