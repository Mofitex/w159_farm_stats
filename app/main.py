"""FastAPI application for the Tribal Wars world 159 loot tracker."""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import config, db, scraper

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("twtracker")


# --------------------------------------------------------------------------
# Background scheduler
# --------------------------------------------------------------------------

async def _scheduler() -> None:
    await asyncio.sleep(3)
    interval = max(0.25, config.POLL_INTERVAL_HOURS) * 3600
    while True:
        try:
            with db.session() as conn:
                since_ok = db.seconds_since_last_ok(conn)
            if since_ok is None or since_ok >= interval:
                log.info("Starting scheduled refresh")
                try:
                    await scraper.run_refresh()
                except Exception:
                    log.exception("Scheduled refresh failed")
                await asyncio.sleep(interval)
                continue
            await asyncio.sleep(max(60, min(interval - since_ok, 900)))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Scheduler error")
            await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    task = asyncio.create_task(_scheduler())
    log.info("Tracker ready for %s", config.WORLD)
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(
    title=f"Tribal Wars {config.WORLD} Loot Tracker",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")

_last_public_refresh = 0.0
_PUBLIC_REFRESH_COOLDOWN = 300.0


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        return None


def _delta_info(
    series: list[dict[str, Any]], hours: float, tolerance_hours: float
) -> tuple[int | None, str | None]:
    """Delta vs the snapshot closest to `hours` before the latest snapshot."""
    if not series:
        return None, None
    latest = series[-1]
    latest_stamp = _parse_iso(latest["polled_at"])
    if latest_stamp is None:
        return None, None

    target = latest_stamp - timedelta(hours=hours)
    tolerance = tolerance_hours * 3600
    best: tuple[float, dict[str, Any]] | None = None
    for point in series[:-1]:
        stamp = _parse_iso(point["polled_at"])
        if stamp is None:
            continue
        diff = abs((stamp - target).total_seconds())
        if diff <= tolerance and (best is None or diff < best[0]):
            best = (diff, point)
    if best is None:
        return None, None
    baseline = best[1]
    return int(latest["score"]) - int(baseline["score"]), baseline["polled_at"]


def _merge_histories(*series_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, int] = {}
    for series in series_list:
        for point in series:
            stamp = point["polled_at"]
            merged[stamp] = merged.get(stamp, 0) + int(point["score"])
    return [{"polled_at": stamp, "score": merged[stamp]} for stamp in sorted(merged)]


def _sort_rows(
    rows: list[dict[str, Any]], sort: str, direction: str, default: str = "score"
) -> list[dict[str, Any]]:
    reverse = direction.lower() == "desc"
    if sort == "name":
        rows.sort(key=lambda r: (r["name"] or "").lower(), reverse=reverse)
        return rows
    allowed = {
        "score",
        "delta_1d",
        "delta_7d",
        "points",
        "villages",
        "rank",
        "loot_res",
        "scavenge",
        "combined",
    }
    if sort not in allowed:
        sort = default
    present = [r for r in rows if r.get(sort) is not None]
    missing = [r for r in rows if r.get(sort) is None]
    present.sort(key=lambda r: r[sort], reverse=reverse)
    return present + missing


def _guild_ranking() -> dict[str, Any]:
    """Aggregate each player's combined total by tribe tag."""
    with db.session() as conn:
        rows = db.combined_dashboard(conn)

    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        tag = (row["tribe"] or "").strip()
        if not tag:
            continue
        guild = groups.setdefault(
            tag,
            {
                "tag": tag,
                "players": 0,
                "points": 0,
                "villages": 0,
                "loot_res": 0,
                "scavenge": 0,
                "combined": 0,
            },
        )
        guild["players"] += 1
        guild["points"] += int(row["points"] or 0)
        guild["villages"] += int(row["villages"] or 0)
        guild["loot_res"] += int(row["loot_res"])
        guild["scavenge"] += int(row["scavenge"])
        guild["combined"] += int(row["combined"])

    guilds = sorted(
        groups.values(),
        key=lambda g: (-g["combined"], -g["points"], g["tag"].lower()),
    )
    for rank, guild in enumerate(guilds, start=1):
        guild["rank"] = rank
        guild["avg"] = (
            round(guild["combined"] / guild["players"]) if guild["players"] else 0
        )

    totals = {
        "guilds": len(guilds),
        "players": sum(g["players"] for g in guilds),
        "points": sum(g["points"] for g in guilds),
        "villages": sum(g["villages"] for g in guilds),
        "loot_res": sum(g["loot_res"] for g in guilds),
        "scavenge": sum(g["scavenge"] for g in guilds),
        "combined": sum(g["combined"] for g in guilds),
    }
    return {"guilds": guilds, "totals": totals, "generated_at": db.utcnow()}


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(config.STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "world": config.WORLD}


@app.get("/api/status")
async def status() -> dict[str, Any]:
    with db.session() as conn:
        last = db.last_poll(conn)
        last_ok = db.last_poll(conn, only_ok=True)
        since_ok = db.seconds_since_last_ok(conn)
        players = db.player_count(conn)
        payload: dict[str, Any] = {
            "world": config.WORLD,
            "running": scraper.is_running(),
            "last_error": scraper.last_error(),
            "players": players,
            "poll_interval_hours": config.POLL_INTERVAL_HOURS,
            "last_poll": last,
            "last_ok_poll": last_ok,
            "seconds_since_ok": since_ok,
            "metrics": {},
        }
        for metric, label in config.METRICS.items():
            rows = db.dashboard(conn, metric)
            total = sum(r["score"] for r in rows)
            tracked = sum(1 for r in rows if r["score"] > 0)
            gainers = [r for r in rows if r["delta_1d"] is not None]
            top = max(gainers, key=lambda r: r["delta_1d"], default=None)
            payload["metrics"][metric] = {
                "label": label,
                "total": total,
                "tracked": tracked,
                "top_gainer": (
                    {
                        "id": top["id"],
                        "name": top["name"],
                        "tribe": top["tribe"],
                        "delta_1d": top["delta_1d"],
                        "score": top["score"],
                    }
                    if top
                    else None
                ),
            }
        if last_ok and last_ok.get("finished_at"):
            finished = _parse_iso(last_ok["finished_at"])
            if finished:
                payload["next_poll_at"] = (
                    finished + timedelta(hours=config.POLL_INTERVAL_HOURS)
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
    return payload


@app.get("/api/players")
async def players(
    metric: str = Query("loot_res"),
    q: str = Query("", max_length=64),
    tribe: list[str] | None = Query(None),
    sort: str = Query("score"),
    direction: str = Query("desc", pattern="^(asc|desc)$"),
    hide_zero: bool = Query(False),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    if metric not in config.METRICS and metric != "combined":
        raise HTTPException(400, f"Unknown metric '{metric}'")

    with db.session() as conn:
        if metric == "combined":
            rows = db.combined_dashboard(conn)
            label = "Combined resources"
        else:
            rows = db.dashboard(conn, metric)
            label = config.METRICS[metric]

    needle = q.strip().lower()
    if needle:
        rows = [
            r
            for r in rows
            if needle in (r["name"] or "").lower()
            or needle in (r["tribe"] or "").lower()
        ]
    if tribe:
        selected = {tag.upper() for tag in tribe if tag and len(tag) <= 32}
        rows = [
            r for r in rows if (r["tribe"] or "").upper() in selected
        ]
    if hide_zero:
        rows = [
            r
            for r in rows
            if (r.get("combined") if metric == "combined" else r.get("score", 0))
        ]

    if metric == "combined" and sort == "score":
        sort = "combined"
    rows = _sort_rows(rows, sort, direction, default="combined" if metric == "combined" else "score")
    total = len(rows)
    page = rows[offset : offset + limit]

    return {
        "metric": metric,
        "label": label,
        "total": total,
        "limit": limit,
        "offset": offset,
        "rows": page,
        "generated_at": db.utcnow(),
    }


@app.get("/api/player/{player_id}")
async def player_detail(player_id: int, days: int = Query(90, ge=1, le=365)) -> dict[str, Any]:
    with db.session() as conn:
        player = db.get_player(conn, player_id)
        if not player:
            raise HTTPException(404, "Player not found")
        metrics: dict[str, Any] = {}
        for metric, label in config.METRICS.items():
            series = db.history(conn, player_id, metric, days=days)
            snap = db.player_snapshot(conn, player_id, metric)
            delta_1d, delta_1d_at = _delta_info(series, 24, 12)
            delta_7d, delta_7d_at = _delta_info(series, 24 * 7, 36)
            metrics[metric] = {
                "label": label,
                "score": int(snap["score"]) if snap else 0,
                "record_date": snap["record_date"] if snap else None,
                "day_rank": snap["rank"] if snap else None,
                "delta_1d": delta_1d,
                "delta_1d_at": delta_1d_at,
                "delta_7d": delta_7d,
                "delta_7d_at": delta_7d_at,
                "history": series,
            }

        loot = metrics["loot_res"]
        scav = metrics["scavenge"]
        combined_series = _merge_histories(loot["history"], scav["history"])
        dates = [
            date
            for date in (loot["record_date"], scav["record_date"])
            if date
        ]
        delta_1d, delta_1d_at = _delta_info(combined_series, 24, 12)
        delta_7d, delta_7d_at = _delta_info(combined_series, 24 * 7, 36)
        metrics["combined"] = {
            "label": "Combined resources",
            "score": loot["score"] + scav["score"],
            "record_date": max(dates) if dates else None,
            "day_rank": None,
            "delta_1d": delta_1d,
            "delta_1d_at": delta_1d_at,
            "delta_7d": delta_7d,
            "delta_7d_at": delta_7d_at,
            "history": combined_series,
            "components": {
                "loot_res": {
                    "score": loot["score"],
                    "record_date": loot["record_date"],
                },
                "scavenge": {
                    "score": scav["score"],
                    "record_date": scav["record_date"],
                },
            },
        }
    return {
        "player": {
            "id": int(player["id"]),
            "name": player["name"],
            "tribe": player["tribe_tag"] or "",
            "points": int(player["points"] or 0),
            "villages": int(player["villages"] or 0),
            "rank": player["rank"],
            "first_seen": player["first_seen"],
            "last_seen": player["last_seen"],
        },
        "metrics": metrics,
        "generated_at": db.utcnow(),
    }


@app.get("/api/history")
async def history(
    player_id: int,
    metric: str = Query("loot_res"),
    days: int = Query(90, ge=1, le=365),
) -> dict[str, Any]:
    if metric not in config.METRICS:
        raise HTTPException(400, f"Unknown metric '{metric}'")
    with db.session() as conn:
        if not db.get_player(conn, player_id):
            raise HTTPException(404, "Player not found")
        series = db.history(conn, player_id, metric, days=days)
    return {"player_id": player_id, "metric": metric, "history": series}


@app.get("/api/tribes")
async def tribe_list() -> dict[str, Any]:
    with db.session() as conn:
        return {"tribes": db.tribes(conn)}


@app.get("/api/guilds")
async def guild_ranking() -> dict[str, Any]:
    return _guild_ranking()


@app.get("/api/daily")
async def daily() -> dict[str, Any]:
    with db.session() as conn:
        days = db.daily_totals(conn)
        players = db.player_count(conn)
        with_records = db.players_with_records(conn)
    totals = {
        "loot_res": sum(d["loot_res"] for d in days),
        "scavenge": sum(d["scavenge"] for d in days),
        "combined": sum(d["combined"] for d in days),
    }
    best = max(days, key=lambda d: d["combined"], default=None)
    return {
        "days": days,
        "totals": totals,
        "best_day": best,
        "players": players,
        "players_with_records": with_records,
        "generated_at": db.utcnow(),
    }


@app.get("/api/daily/players")
async def daily_players(
    date: str = Query("", max_length=16),
    q: str = Query("", max_length=64),
    sort: str = Query("combined"),
    direction: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    with db.session() as conn:
        days = db.daily_totals(conn)
        dates = [d["date"] for d in reversed(days)]
        selected = date.strip()
        if not selected:
            selected = dates[0] if dates else "all"
        effective_date = None if selected.lower() == "all" else selected
        rows = db.daily_players(conn, effective_date)

    needle = q.strip().lower()
    if needle:
        rows = [
            r
            for r in rows
            if needle in (r["name"] or "").lower()
            or needle in (r["tribe"] or "").lower()
        ]

    rows = _sort_rows(rows, sort, direction, default="combined")
    total = len(rows)
    return {
        "date": selected,
        "dates": dates,
        "total": total,
        "limit": limit,
        "offset": offset,
        "rows": rows[offset : offset + limit],
        "generated_at": db.utcnow(),
    }


@app.post("/api/refresh")
async def refresh() -> dict[str, Any]:
    global _last_public_refresh
    if scraper.is_running():
        return {"started": False, "message": "A refresh is already running."}
    now = time.monotonic()
    if now - _last_public_refresh < _PUBLIC_REFRESH_COOLDOWN:
        remaining = int(_PUBLIC_REFRESH_COOLDOWN - (now - _last_public_refresh))
        return {
            "started": False,
            "message": f"Please wait {remaining}s before refreshing again.",
        }
    _last_public_refresh = now
    asyncio.create_task(_refresh_task())
    return {"started": True, "message": "Refresh started. This can take a minute or two."}


@app.post("/api/cron/refresh")
async def cron_refresh(
    x_refresh_token: str | None = Header(default=None),
) -> dict[str, Any]:
    if not config.CRON_TOKEN or x_refresh_token != config.CRON_TOKEN:
        raise HTTPException(401, "Invalid refresh token")
    if scraper.is_running():
        return {"started": False, "message": "A refresh is already running."}
    asyncio.create_task(_refresh_task())
    return {"started": True, "message": "Scheduled refresh started."}


async def _refresh_task() -> None:
    try:
        await scraper.run_refresh()
    except Exception:
        log.exception("Manual refresh failed")


@app.get("/api/export.csv")
async def export_csv(metric: str = Query("loot_res")) -> Response:
    if metric not in config.METRICS and metric != "combined":
        raise HTTPException(400, f"Unknown metric '{metric}'")
    with db.session() as conn:
        if metric == "combined":
            rows = db.combined_dashboard(conn)
        else:
            rows = db.dashboard(conn, metric)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    if metric == "combined":
        rows = _sort_rows(rows, "combined", "desc", default="combined")
        writer.writerow(
            [
                "rank",
                "player_id",
                "name",
                "tribe",
                "points",
                "villages",
                "resources_plundered",
                "resources_gathered",
                "combined",
                "loot_date",
                "scavenge_date",
                "delta_24h",
                "delta_7d",
            ]
        )
        for i, row in enumerate(rows, start=1):
            writer.writerow(
                [
                    i,
                    row["id"],
                    row["name"],
                    row["tribe"],
                    row["points"],
                    row["villages"],
                    row["loot_res"],
                    row["scavenge"],
                    row["combined"],
                    row["loot_date"] or "",
                    row["scavenge_date"] or "",
                    "" if row["delta_1d"] is None else row["delta_1d"],
                    "" if row["delta_7d"] is None else row["delta_7d"],
                ]
            )
    else:
        rows = _sort_rows(rows, "score", "desc")
        writer.writerow(
            [
                "rank",
                "player_id",
                "name",
                "tribe",
                "points",
                "villages",
                f"{metric}_best_day",
                "record_date",
                "day_rank",
                "delta_24h",
                "delta_7d",
            ]
        )
        for i, row in enumerate(rows, start=1):
            writer.writerow(
                [
                    i,
                    row["id"],
                    row["name"],
                    row["tribe"],
                    row["points"],
                    row["villages"],
                    row["score"],
                    row["record_date"] or "",
                    row["day_rank"] or "",
                    "" if row["delta_1d"] is None else row["delta_1d"],
                    "" if row["delta_7d"] is None else row["delta_7d"],
                ]
            )
    filename = f"{config.WORLD}_{metric}.csv"
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/export_daily.csv")
async def export_daily_csv() -> Response:
    with db.session() as conn:
        days = db.daily_totals(conn)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["date", "resources_plundered", "resources_gathered", "combined", "players"]
    )
    for day in reversed(days):
        writer.writerow(
            [
                day["date"],
                day["loot_res"],
                day["scavenge"],
                day["combined"],
                day["players"],
            ]
        )
    filename = f"{config.WORLD}_daily_totals.csv"
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/export_daily_players.csv")
async def export_daily_players_csv(date: str = Query("", max_length=16)) -> Response:
    with db.session() as conn:
        days = db.daily_totals(conn)
        dates = [d["date"] for d in reversed(days)]
        selected = date.strip() or (dates[0] if dates else "all")
        effective_date = None if selected.lower() == "all" else selected
        rows = db.daily_players(conn, effective_date)

    rows = _sort_rows(rows, "combined", "desc", default="combined")
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "rank",
            "player_id",
            "name",
            "tribe",
            "points",
            "resources_plundered",
            "resources_gathered",
            "combined",
            "loot_date",
            "scavenge_date",
        ]
    )
    for i, row in enumerate(rows, start=1):
        writer.writerow(
            [
                i,
                row["id"],
                row["name"],
                row["tribe"],
                row["points"],
                row["loot_res"],
                row["scavenge"],
                row["combined"],
                row["loot_date"] or "",
                row["scavenge_date"] or "",
            ]
        )
    filename = f"{config.WORLD}_combined_by_player_{selected}.csv"
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/export_guilds.csv")
async def export_guilds_csv() -> Response:
    data = _guild_ranking()
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "rank",
            "guild",
            "players",
            "points",
            "villages",
            "resources_plundered",
            "resources_gathered",
            "combined",
            "avg_per_player",
        ]
    )
    for guild in data["guilds"]:
        writer.writerow(
            [
                guild["rank"],
                guild["tag"],
                guild["players"],
                guild["points"],
                guild["villages"],
                guild["loot_res"],
                guild["scavenge"],
                guild["combined"],
                guild["avg"],
            ]
        )
    filename = f"{config.WORLD}_guild_ranking.csv"
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
