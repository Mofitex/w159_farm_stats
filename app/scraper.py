"""Scraper for the public Tribal Wars world data and daily rankings."""

from __future__ import annotations

import asyncio
import gzip
import html
import logging
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from . import config, db

log = logging.getLogger("twtracker.scraper")

_running = False
_last_error: str | None = None
_lock = asyncio.Lock()

_TAG_RE = re.compile(r"<[^>]+>")
_ROW_RE = re.compile(r"<tr[^>]*>([\s\S]*?)</tr>")
_CELL_RE = re.compile(r'<td class="lit-item[^"]*">([\s\S]*?)</td>')
_PLAYER_ID_RE = re.compile(r"info_player(?:&amp;|&)id=(\d+)")
_ALLY_RE = re.compile(
    r"info_ally(?:&amp;|&)id=(\d+)[^>]*>([\s\S]*?)</a>"
)
_DATE_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def _clean(value: str) -> str:
    return html.unescape(_TAG_RE.sub("", value)).replace("\xa0", " ").strip()


def _as_int(value: str | None, default: int = 0) -> int:
    if value is None:
        return default
    digits = re.sub(r"\D", "", value)
    return int(digits) if digits else default


def _parse_score(cell: str) -> int:
    # en_DK formats thousands with dots: 20.201.795
    return _as_int(_clean(cell))


def _parse_record_date(cell: str, today: datetime) -> str | None:
    text = _clean(cell).lower()
    if text in {"today", "hoy"}:
        return today.strftime("%Y-%m-%d")
    if text in {"yesterday", "ayer"}:
        return (today - timedelta(days=1)).strftime("%Y-%m-%d")
    match = _DATE_RE.search(text)
    if match:
        day, month, year = (int(x) for x in match.groups())
        try:
            return datetime(year, month, day, tzinfo=timezone.utc).strftime(
                "%Y-%m-%d"
            )
        except ValueError:
            return None
    return None


def is_running() -> bool:
    return _running or _lock.locked()


def _rankings_cutoff(now: datetime) -> datetime:
    return now.replace(
        hour=config.RANKINGS_HOUR_UTC,
        minute=config.RANKINGS_MINUTE_UTC,
        second=0,
        microsecond=0,
    )


def next_rankings_at(now: datetime | None = None) -> datetime:
    """Earliest moment the "In a day" rankings may be read again."""
    now = now or datetime.now(timezone.utc)
    cutoff = _rankings_cutoff(now)
    if now < cutoff:
        return cutoff  # before 00:10 UTC: wait for today's window
    with db.session() as conn:
        done = db.rankings_fetched_since(conn, cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return cutoff + timedelta(days=1) if done else now


def rankings_due(now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    return next_rankings_at(now) <= now


def cooldown_remaining() -> int:
    """Seconds until another collection may start (0 = allowed now)."""
    with db.session() as conn:
        since = db.seconds_since_last_attempt(conn)
    if since is None:
        return 0
    return max(0, int(config.MIN_REFRESH_SECONDS - since))


def last_error() -> str | None:
    return _last_error


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

async def _fetch(client: httpx.AsyncClient, url: str, retries: int = 3) -> str:
    last: Exception | None = None
    for attempt in range(retries):
        try:
            response = await client.get(url)
            if response.status_code == 200:
                return response.text
            last = RuntimeError(f"HTTP {response.status_code} for {url}")
            if response.status_code in (403, 404, 429):
                # Do not hammer a blocked endpoint.
                break
        except Exception as exc:  # network errors
            last = exc
        await asyncio.sleep(1.5 * (attempt + 1))
    raise RuntimeError(str(last) if last else f"Failed to fetch {url}")


async def _fetch_world_file(client: httpx.AsyncClient, name: str) -> str:
    """Download /map/<name>.txt, preferring the gzip-compressed copy.

    InnoGames publishes every world data file also as ``<name>.txt.gz``,
    which is several times smaller. Fall back to the plain file only if the
    compressed one is unavailable.
    """
    url = f"{config.BASE_URL}/map/{name}.txt.gz"
    try:
        response = await client.get(url)
        if response.status_code == 200:
            raw = response.content
            # httpx already undoes a gzip *Content-Encoding*; a .gz file is
            # usually served as application/gzip and must be unpacked here.
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", errors="replace")
        log.warning("%s returned HTTP %s, falling back to .txt", url, response.status_code)
    except (httpx.HTTPError, OSError, EOFError) as exc:
        log.warning("%s failed (%s), falling back to .txt", url, exc)
    await asyncio.sleep(config.REQUEST_DELAY)
    return await _fetch(client, f"{config.BASE_URL}/map/{name}.txt", retries=1)


# --------------------------------------------------------------------------
# World data
# --------------------------------------------------------------------------

async def fetch_world(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    allies_txt = await _fetch_world_file(client, "ally")
    await asyncio.sleep(config.REQUEST_DELAY)
    players_txt = await _fetch_world_file(client, "player")

    allies: dict[int, str] = {}
    for line in allies_txt.splitlines():
        parts = line.split(",")
        if len(parts) < 8:
            continue
        try:
            allies[int(parts[0])] = urllib.parse.unquote_plus(parts[2])
        except ValueError:
            continue

    players: list[dict[str, Any]] = []
    for line in players_txt.splitlines():
        parts = line.split(",")
        if len(parts) < 6:
            continue
        try:
            player_id = int(parts[0])
            ally_id = int(parts[2]) if parts[2] else 0
            villages = int(parts[3])
            points = int(parts[4])
            rank = int(parts[5])
        except ValueError:
            continue
        players.append(
            {
                "id": player_id,
                "name": urllib.parse.unquote_plus(parts[1]),
                "tribe_id": ally_id or None,
                "tribe_tag": allies.get(ally_id),
                "points": points,
                "villages": villages,
                "rank": rank,
            }
        )

    if len(players) < 50:
        raise RuntimeError(f"World player list looks wrong ({len(players)} players)")
    return players


# --------------------------------------------------------------------------
# Ranking pages
# --------------------------------------------------------------------------

def parse_ranking_rows(page: str, today: datetime) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row_match in _ROW_RE.finditer(page):
        cells = _CELL_RE.findall(row_match.group(1))
        if len(cells) < 5:
            continue
        id_match = _PLAYER_ID_RE.search(cells[1])
        if not id_match:
            continue

        ally_match = _ALLY_RE.search(cells[2])
        tribe = _clean(ally_match.group(2)) if ally_match else ""

        rows.append(
            {
                "rank": _as_int(_clean(cells[0])),
                "player_id": int(id_match.group(1)),
                "name": _clean(cells[1]),
                "tribe": tribe,
                "score": _parse_score(cells[3]),
                "record_date": _parse_record_date(cells[4], today),
            }
        )
    return rows


async def fetch_ranking(
    client: httpx.AsyncClient, metric: str
) -> list[dict[str, Any]]:
    today = datetime.now(timezone.utc)
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    offset = 0

    for page in range(config.MAX_PAGES):
        url = (
            f"{config.BASE_URL}/guest.php?village=null&screen=ranking"
            f"&mode=in_a_day&type={metric}"
        )
        if offset:
            url += f"&offset={offset}"
        page_html = await _fetch(client, url)
        parsed = parse_ranking_rows(page_html, today)
        fresh = [r for r in parsed if r["player_id"] not in seen]
        if not fresh:
            break
        rows.extend(fresh)
        seen.update(r["player_id"] for r in fresh)
        if len(parsed) < 25:
            break
        offset += 25
        await asyncio.sleep(config.REQUEST_DELAY)

    if len(rows) < 10:
        raise RuntimeError(
            f"Ranking '{metric}' returned only {len(rows)} rows - aborting to avoid "
            "recording false zeros"
        )
    return rows


# --------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------

def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": config.USER_AGENT},
        timeout=httpx.Timeout(30.0, connect=15.0),
        follow_redirects=True,
    )


async def _refresh_world_only() -> dict[str, Any]:
    """Update names/tribes/points from the world files, no ranking pages.

    Called (under _lock) when today's "In a day" rankings were already read.
    No snapshots are written, so scores and deltas stay untouched.
    """
    global _running, _last_error
    _running = True
    poll_id: int | None = None
    try:
        with db.session() as conn:
            poll_id = db.create_poll(conn, db.utcnow(), "world")
        async with _http_client() as client:
            players = await fetch_world(client)
        with db.session() as conn:
            db.upsert_players(conn, players, db.utcnow())
            db.finish_poll(conn, poll_id, "ok", 0)
        _last_error = None
        nxt = next_rankings_at().strftime("%Y-%m-%d %H:%M UTC")
        log.info("World-only refresh complete: %s players", len(players))
        return {
            "started": True,
            "ok": True,
            "poll_id": poll_id,
            "players": len(players),
            "rows": 0,
            "rankings": False,
            "message": f"Rankings already collected today; next read {nxt}.",
        }
    except Exception as exc:
        _last_error = str(exc)
        log.exception("World refresh failed")
        if poll_id is not None:
            with db.session() as conn:
                db.finish_poll(conn, poll_id, "error", 0, str(exc))
        raise
    finally:
        _running = False


async def run_refresh() -> dict[str, Any]:
    global _running, _last_error

    if _running:
        return {"started": False, "message": "A refresh is already running."}

    async with _lock:
        # Hard floor between collections (checked under the lock so two
        # triggers cannot both pass it).
        wait = cooldown_remaining()
        if wait > 0:
            return {
                "started": False,
                "message": (
                    f"Data was collected less than an hour ago. "
                    f"Next refresh allowed in {wait // 60} min."
                ),
                "retry_after": wait,
            }
        if not rankings_due():
            return await _refresh_world_only()
        _running = True
        started = db.utcnow()
        poll_id: int | None = None
        try:
            with db.session() as conn:
                poll_id = db.create_poll(conn, started, "full")

            async with _http_client() as client:
                players = await fetch_world(client)
                await asyncio.sleep(config.REQUEST_DELAY)

                rankings: dict[str, list[dict[str, Any]]] = {}
                for metric in config.METRICS:
                    rankings[metric] = await fetch_ranking(client, metric)
                    await asyncio.sleep(config.REQUEST_DELAY)

            # Ranking rows can contain players that just joined and are not in
            # player.txt yet; add them so they are not lost.
            known = {p["id"] for p in players}
            for metric, rows in rankings.items():
                for row in rows:
                    if row["player_id"] not in known:
                        players.append(
                            {
                                "id": row["player_id"],
                                "name": row["name"],
                                "tribe_id": None,
                                "tribe_tag": row["tribe"] or None,
                                "points": 0,
                                "villages": 0,
                                "rank": None,
                            }
                        )
                        known.add(row["player_id"])

            now = db.utcnow()
            total_rows = 0
            with db.session() as conn:
                db.upsert_players(conn, players, now)
                for metric, rows in rankings.items():
                    by_id = {r["player_id"]: r for r in rows}
                    snapshots: list[tuple[Any, ...]] = []
                    for player in players:
                        hit = by_id.get(player["id"])
                        snapshots.append(
                            (
                                poll_id,
                                now,
                                player["id"],
                                metric,
                                hit["score"] if hit else 0,
                                hit["record_date"] if hit else None,
                                hit["rank"] if hit else None,
                            )
                        )
                    db.insert_snapshots(conn, snapshots)
                    total_rows += len(snapshots)
                db.finish_poll(conn, poll_id, "ok", total_rows)

            _last_error = None
            log.info(
                "Refresh complete: %s players, %s snapshot rows",
                len(players),
                total_rows,
            )
            return {
                "started": True,
                "ok": True,
                "poll_id": poll_id,
                "players": len(players),
                "rows": total_rows,
                "rankings": True,
            }
        except Exception as exc:
            _last_error = str(exc)
            log.exception("Refresh failed")
            if poll_id is not None:
                with db.session() as conn:
                    db.finish_poll(conn, poll_id, "error", 0, str(exc))
            raise
        finally:
            _running = False
