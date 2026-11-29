# World 159 Loot Tracker

A small self-hosted web app that tracks **resources plundered** and **resources gathered**
(for every player in **Tribal Wars EN world 159** (`en159.tribalwars.net`).

It collects the public *“In a day”* rankings, stores a snapshot on every poll, and shows
leaderboards with 24 h / 7 d deltas, a **Combined** tab (plundered + gathered per player),
per-player record-growth charts, and a **Guilds** ranking by combined resources.

---

## Quick start (Windows)

1. Double-click **`setup.bat`** (creates `.venv` and installs dependencies).
2. Double-click **`run.bat`** — it opens <http://127.0.0.1:8000>.

The first poll runs automatically a few seconds after the server starts and takes
roughly 1–3 minutes (≈120 polite page requests).

### Manual start

```bat
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### One-off collection (no web server)

```bat
.venv\Scripts\python.exe refresh.py
```

You can schedule this with Windows Task Scheduler if you prefer not to keep the app open.

---

## What the data actually is

InnoGames does **not** publish a cumulative lifetime loot/gather total. What *is* public is
the **“In a day”** ranking:

| Page | Meaning |
| --- | --- |
| `/guest.php?village=null&screen=ranking&mode=in_a_day&type=loot_res` | **Resources plundered** — each player's best single day |
| `...&type=scavenge` | **Resources gathered** — each player's best single day |

Each row contains the player, tribe, the **best-day score**, and the **date that record was set**.
The tracker therefore:

* snapshots both leaderboards on every poll (every 24 h by default);
* computes 24 h and 7 d **deltas from record growth**;
* keeps full history in SQLite so charts get better over time.

The world opened on **2026-11-25**, so this project starts collecting close to day one.
Historical daily totals before the first run are not retrievable — the game exposes no date filter.

Other public world data used: `/map/player.txt` and `/map/ally.txt` (IDs, names, points,
villages, tribe tags).

### A note on deltas

Because the source is a *record*, a flat line means the player did not beat their best day.
Deltas are exact for “new record minus old record”, not a reconstruction of every attack.
Negative deltas should not occur.

---

## Configuration

Environment variables (all optional):

| Variable | Default | Description |
| --- | --- | --- |
| `TW_WORLD` | `en159` | World subdomain, e.g. `en157` |
| `POLL_INTERVAL_HOURS` | `24` | Background collection interval (hours) |
| `REQUEST_DELAY` | `0.6` | Seconds between page requests |
| `MAX_PAGES` | `400` | Safety cap on leaderboard pagination |

The database lives at `data/tracker.db`.

---

## API

| Endpoint | Description |
| --- | --- |
| `GET /api/status` | World totals, last poll, running state, top 24 h gainers |
| `GET /api/players?metric=loot_res&q=&tribe=TAG&tribe=TAG2&sort=score&direction=desc&limit=50&offset=0&hide_zero=false` | Paginated leaderboard (`metric` = `loot_res`, `scavenge`, or `combined`; repeat `tribe` for a multi-tribe filter) |
| `GET /api/player/{id}?days=90` | Player details + history for both metrics |
| `GET /api/history?player_id=&metric=&days=90` | Raw snapshot series |
| `GET /api/tribes` | Tribe list with player counts |
| `GET /api/guilds` | All guilds ranked by combined plundered + gathered |
| `GET /api/export_guilds.csv` | CSV export of the guild ranking |
| `GET /api/daily` | Combined plundered + gathered totals per record date |
| `GET /api/daily/players?date=&q=&sort=combined&limit=50&offset=0` | Per-player combined breakdown (date or `all`) |
| `GET /api/export_daily.csv` | CSV export of daily combined totals |
| `GET /api/export_daily_players.csv?date=` | CSV export of the per-player breakdown |
| `POST /api/refresh` | Start a collection pass now |
| `GET /api/export.csv?metric=loot_res` | CSV export of the leaderboard |
| `GET /docs` | Interactive OpenAPI docs |

---

## Project layout

```
tw-loot-tracker/
├─ app/
│  ├─ config.py         settings
│  ├─ db.py             SQLite schema + queries
│  ├─ scraper.py        world files + “in a day” ranking parser
│  ├─ main.py           FastAPI routes + scheduler
│  └─ static/           dashboard (HTML/CSS/JS)
├─ data/tracker.db      created on first run
├─ refresh.py           one-shot collector
├─ setup.bat
├─ run.bat
└─ requirements.txt
```

---

## Being a good citizen

This scrapes public guest pages. Keep the default delay and interval; do not parallelise
aggressively. Tribal Wars' game rules apply to automated access — use responsibly and at
your own risk. The app never logs in and never touches private account data.
