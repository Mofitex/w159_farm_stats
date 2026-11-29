"""Scraper for the public Tribal Wars world data and daily rankings."""

from __future__ import annotations

import asyncio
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


# --------------------------------------------------------------------------
# World data
# --------------------------------------------------------------------------

async def fetch_world(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    allies_txt = await _fetch(client, f"{config.BASE_URL}/map/ally.txt")
    await asyncio.sleep(config.REQUEST_DELAY)
    players_txt = await _fetch(client, f"{config.BASE_URL}/map/player.txt")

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

async def run_refresh() -> dict[str, Any]:
    global _running, _last_error

    if _running:
        return {"started": False, "message": "A refresh is already running."}

    async with _lock:
        _running = True
        started = db.utcnow()
        poll_id: int | None = None
        try:
            with db.session() as conn:
                poll_id = db.create_poll(conn, started)

            timeout = httpx.Timeout(30.0, connect=15.0)
            async with httpx.AsyncClient(
                headers={"User-Agent": config.USER_AGENT},
                timeout=timeout,
                follow_redirects=True,
            ) as client:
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
