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

* snapshots both leaderboards once per UTC day, after 00:10 UTC;
* computes 24 h and 7 d **deltas from record growth**;
* keeps full history in SQLite so charts get better over time.

The world opened on **2026-11-25**, so this project starts collecting close to day one.
Historical daily totals before the first run are not retrievable — the game exposes no date filter.

Other public world data used: `/map/player.txt` and `/map/ally.txt` (IDs, names, points,
villages, tribe tags).

### A note on deltas

The source is a *record*, so a flat delta means the player did not beat their best day.
A delta is “new best-day record minus the earlier best-day record” — **not** a reconstruction
of every attack or scavenging run. A player can loot a lot and still show 0 if the new day
does not beat their record.

Δ 24h / Δ 7d compare the latest snapshot with the **nearest snapshot to 24h / 7d earlier**
(±12h / ±36h), not a strict “at or before” cutoff. This matters because daily polls drift by
minutes: a strict cutoff can skip yesterday’s poll and compare against two days ago. Hover any
delta in the UI to see the exact baseline timestamp. `—` means no suitable baseline poll exists
yet. Negative deltas should not occur.

---

## Configuration

Environment variables (all optional):

| Variable | Default | Description |
| --- | --- | --- |
| `TW_WORLD` | `en159` | World subdomain, e.g. `en157` |
| `REQUEST_DELAY` | `1.0` | Seconds between page requests (minimum 0.5) |
| `MAX_PAGES` | `400` | Safety cap on leaderboard pagination |
| `REFRESH_TOKEN` | *(empty)* | Secret for `POST /api/cron/refresh`; empty disables the endpoint |
| `ALLOW_PUBLIC_REFRESH` | `1` | Show a working "Refresh now" button to visitors (`0` returns 403) |
| `TW_CONTACT` | *(empty)* | URL or forum nick added to the User-Agent so InnoGames can reach you |
| `ENABLE_DOCS` | `0` | Expose `/docs` and `/openapi.json` |

### Rate limit towards InnoGames

**"In a day" rankings:** read **once per UTC day**, never before **00:10 UTC** (so the game has
finished processing the previous day). Once today's rankings are stored, any manual or cron
refresh only updates `player.txt` / `ally.txt` (names, tribes, points) and does **not** request
the ranking pages again. Between 00:00 and 00:10 UTC the rankings are never requested.

**World files:**

InnoGames regenerates the public world data once per hour and asks tools not to download it
more often. The tracker enforces a **hard 1-hour floor** between collections, counted from the
start of the previous attempt (failed ones included). The scheduler, the "Refresh now" button and
the cron endpoint all obey it; there is no setting to lower it.

World files are fetched as `/map/ally.txt.gz` and `/map/player.txt.gz` (falling back to the plain
`.txt` only if the compressed copy fails).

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
| `POST /api/refresh` | Start a collection pass now (public UI, 5 min cooldown) |
| `POST /api/cron/refresh` | Secured daily trigger (`X-Refresh-Token`) |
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

## Deploy with daily refresh

GitHub Pages cannot run this app: it needs Python, SQLite and a scheduled scraper.
Use GitHub for the code and a small Docker host with a persistent disk.

### 1. Upload to GitHub

```bash
git remote add origin https://github.com/Mofitex/w159_farm_stats.git
git push -u origin main
```

### 2. Deploy the container

Use the included `Dockerfile` on any host with a persistent volume
(Render, Railway, Fly.io, a VPS...).

- **Persistent disk** mounted at `/data` (SQLite lives there)
- Environment:
  - `TW_DATA_DIR=/data`
  - `REFRESH_TOKEN=<long random secret>`
- Health check path: `/api/health`
- The app listens on `$PORT` (default `8000`)

Render example:

1. **New → Web Service**, connect this repo, choose **Docker**.
2. Add a disk: mount path `/data`, 1 GB.
3. Add the environment variables above.
4. Set the health check path to `/api/health`.

### 3. Daily refresh at a fixed time

The included workflow `.github/workflows/daily-refresh.yml` runs at **00:20 UTC**,
calls the secured endpoint and waits for completion.

In the GitHub repo, open **Settings → Secrets and variables → Actions** and add:

| Secret | Value |
| --- | --- |
| `APP_URL` | `https://your-service.onrender.com` |
| `REFRESH_TOKEN` | the same secret configured on the host |

Run it manually from **Actions → Daily data refresh → Run workflow**.
Edit the `cron:` line to change the time. GitHub cron is UTC and can be delayed a
few minutes; adjust for daylight saving if you need a fixed local time.

> Free hosts may sleep. The workflow request wakes the service, and the persistent
> disk keeps the SQLite history. Without a persistent disk the database is lost on
> every restart/redeploy.

The app also has an internal 24 h scheduler, but the GitHub Action guarantees a run
even after a sleep, restart or redeploy. To start with the local history, copy
`data/tracker.db` into the mounted volume once.

---

## Being a good citizen

This scrapes public guest pages. Keep the default delay and interval; do not parallelise
aggressively. Tribal Wars' game rules apply to automated access — use responsibly and at
your own risk. The app never logs in and never touches private account data.
