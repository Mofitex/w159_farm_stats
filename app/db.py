"""SQLite storage layer for the Tribal Wars loot tracker."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .config import DATA_DIR, METRICS

DB_PATH = DATA_DIR / "tracker.db"


def utcnow() -> str:
    """Consistent, lexicographically sortable UTC timestamp."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = connect()
    try:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;

            CREATE TABLE IF NOT EXISTS players (
                id          INTEGER PRIMARY KEY,
                name        TEXT NOT NULL,
                tribe_id    INTEGER,
                tribe_tag   TEXT,
                points      INTEGER,
                villages    INTEGER,
                rank        INTEGER,
                first_seen  TEXT NOT NULL,
                last_seen   TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS polls (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at  TEXT NOT NULL,
                finished_at TEXT,
                status      TEXT NOT NULL DEFAULT 'running',
                rows        INTEGER NOT NULL DEFAULT 0,
                error       TEXT
            );

            CREATE TABLE IF NOT EXISTS snapshots (
                poll_id     INTEGER NOT NULL,
                polled_at   TEXT NOT NULL,
                player_id   INTEGER NOT NULL,
                metric      TEXT NOT NULL,
                score       INTEGER NOT NULL DEFAULT 0,
                record_date TEXT,
                rank        INTEGER,
                PRIMARY KEY (poll_id, player_id, metric)
            );

            CREATE INDEX IF NOT EXISTS idx_snap_metric_time
                ON snapshots (metric, polled_at);
            CREATE INDEX IF NOT EXISTS idx_snap_player_metric_time
                ON snapshots (player_id, metric, polled_at);
            CREATE INDEX IF NOT EXISTS idx_players_tribe
                ON players (tribe_tag);
            """
        )
        conn.commit()
        # Migration: 'full' polls fetch the "In a day" rankings and write
        # snapshots; 'world' polls only refresh player.txt / ally.txt.
        poll_cols = {r[1] for r in conn.execute("PRAGMA table_info(polls)")}
        if "kind" not in poll_cols:
            conn.execute("ALTER TABLE polls ADD COLUMN kind TEXT NOT NULL DEFAULT 'full'")
            conn.commit()
        with conn:
            conn.execute(
                """
                UPDATE polls
                SET status='error',
                    finished_at=?,
                    error=COALESCE(error, 'Interrupted by restart')
                WHERE status='running'
                """,
                (utcnow(),),
            )
    finally:
        conn.close()


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Poll lifecycle
# --------------------------------------------------------------------------

def create_poll(conn: sqlite3.Connection, started_at: str, kind: str = "full") -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO polls (started_at, status, kind) VALUES (?, 'running', ?)",
            (started_at, kind),
        )
    return int(cur.lastrowid)


def finish_poll(
    conn: sqlite3.Connection,
    poll_id: int,
    status: str,
    rows: int = 0,
    error: str | None = None,
) -> None:
    with conn:
        conn.execute(
            "UPDATE polls SET finished_at=?, status=?, rows=?, error=? WHERE id=?",
            (utcnow(), status, rows, error, poll_id),
        )


def last_poll(conn: sqlite3.Connection, only_ok: bool = False) -> dict[str, Any] | None:
    sql = "SELECT * FROM polls"
    if only_ok:
        # "Last successful poll" means the last time the rankings were read.
        sql += " WHERE status='ok' AND kind='full'"
    sql += " ORDER BY id DESC LIMIT 1"
    row = conn.execute(sql).fetchone()
    return dict(row) if row else None


def _seconds_since(value: str | None) -> float | None:
    if not value:
        return None
    try:
        ts = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - ts).total_seconds()


def seconds_since_last_ok(conn: sqlite3.Connection) -> float | None:
    row = conn.execute(
        "SELECT finished_at FROM polls WHERE status='ok' AND kind='full' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return _seconds_since(row["finished_at"]) if row else None


def seconds_since_last_attempt(conn: sqlite3.Connection) -> float | None:
    """Seconds since the most recent poll *started*, whatever its outcome.

    Used to enforce the minimum gap between requests to InnoGames: failed
    polls count too, so errors never turn into a retry storm.
    """
    row = conn.execute(
        "SELECT started_at FROM polls ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return _seconds_since(row["started_at"]) if row else None


def rankings_fetched_since(conn: sqlite3.Connection, since_iso: str) -> bool:
    """True if the "In a day" rankings were read successfully at/after since_iso."""
    row = conn.execute(
        "SELECT 1 FROM polls WHERE status='ok' AND kind='full' AND started_at >= ? LIMIT 1",
        (since_iso,),
    ).fetchone()
    return row is not None


# --------------------------------------------------------------------------
# Players / snapshots
# --------------------------------------------------------------------------

def upsert_players(
    conn: sqlite3.Connection, players: Iterable[dict[str, Any]], now: str
) -> None:
    payload = [
        {
            "id": p["id"],
            "name": p["name"],
            "tribe_id": p.get("tribe_id"),
            "tribe_tag": p.get("tribe_tag"),
            "points": p.get("points", 0),
            "villages": p.get("villages", 0),
            "rank": p.get("rank"),
            "first_seen": now,
            "last_seen": now,
        }
        for p in players
    ]
    with conn:
        conn.executemany(
            """
            INSERT INTO players
                (id, name, tribe_id, tribe_tag, points, villages, rank,
                 first_seen, last_seen)
            VALUES
                (:id, :name, :tribe_id, :tribe_tag, :points, :villages, :rank,
                 :first_seen, :last_seen)
            ON CONFLICT(id) DO UPDATE SET
                name      = excluded.name,
                tribe_id  = excluded.tribe_id,
                tribe_tag = excluded.tribe_tag,
                points    = excluded.points,
                villages  = excluded.villages,
                rank      = excluded.rank,
                last_seen = excluded.last_seen
            """,
            payload,
        )


def insert_snapshots(
    conn: sqlite3.Connection, rows: Iterable[tuple[Any, ...]]
) -> None:
    with conn:
        conn.executemany(
            """
            INSERT OR REPLACE INTO snapshots
                (poll_id, polled_at, player_id, metric, score, record_date, rank)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            list(rows),
        )


def _parse_ts(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _poll_offsets(conn: sqlite3.Connection, metric: str) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT s.poll_id, MAX(s.polled_at) AS polled_at
        FROM snapshots s
        JOIN polls p ON p.id = s.poll_id
        WHERE s.metric=? AND p.status='ok'
        GROUP BY s.poll_id
        ORDER BY s.poll_id DESC
        """,
        (metric,),
    ).fetchall()


def _state_map(
    conn: sqlite3.Connection, metric: str, poll_id: int | None = None
) -> dict[int, sqlite3.Row]:
    """Snapshot rows for one poll (default: the latest successful poll)."""
    if poll_id is None:
        row = conn.execute(
            """
            SELECT MAX(s.poll_id)
            FROM snapshots s
            JOIN polls p ON p.id = s.poll_id
            WHERE s.metric=? AND p.status='ok'
            """,
            (metric,),
        ).fetchone()
        if not row or row[0] is None:
            return {}
        poll_id = int(row[0])

    rows = conn.execute(
        """
        SELECT player_id, score, record_date, rank, polled_at
        FROM snapshots
        WHERE metric=? AND poll_id=?
        """,
        (metric, poll_id),
    )
    return {int(r["player_id"]): r for r in rows}


def _closest_poll(
    conn: sqlite3.Connection,
    metric: str,
    latest: sqlite3.Row,
    target_hours: float,
    tolerance_hours: float,
) -> sqlite3.Row | None:
    """Pick the poll closest to `latest` minus `target_hours`.

    A strict "at or before 24h ago" cutoff is wrong when daily polls drift
    slightly later each day: it skips yesterday's poll and compares against
    the poll from two days ago. Picking the nearest poll with a tolerance
    compares the intended day instead.
    """
    latest_t = _parse_ts(latest["polled_at"])
    target = latest_t - timedelta(hours=target_hours)
    tolerance = tolerance_hours * 3600
    best: tuple[float, sqlite3.Row] | None = None
    for row in _poll_offsets(conn, metric):
        if int(row["poll_id"]) == int(latest["poll_id"]):
            continue
        diff = abs((_parse_ts(row["polled_at"]) - target).total_seconds())
        if diff <= tolerance and (best is None or diff < best[0]):
            best = (diff, row)
    return best[1] if best else None


def dashboard(conn: sqlite3.Connection, metric: str) -> list[dict[str, Any]]:
    players = [dict(r) for r in conn.execute("SELECT * FROM players")]
    polls = _poll_offsets(conn, metric)
    if not polls:
        return []

    latest = polls[0]
    day_poll = _closest_poll(conn, metric, latest, 24, 12)
    week_poll = _closest_poll(conn, metric, latest, 24 * 7, 36)

    latest_map = _state_map(conn, metric, int(latest["poll_id"]))
    day_map = _state_map(conn, metric, int(day_poll["poll_id"])) if day_poll else {}
    week_map = (
        _state_map(conn, metric, int(week_poll["poll_id"])) if week_poll else {}
    )

    out: list[dict[str, Any]] = []
    for p in players:
        cur = latest_map.get(int(p["id"]))
        d1 = day_map.get(int(p["id"]))
        d7 = week_map.get(int(p["id"]))
        score = int(cur["score"]) if cur else 0
        out.append(
            {
                "id": int(p["id"]),
                "name": p["name"],
                "tribe": p["tribe_tag"] or "",
                "points": int(p["points"] or 0),
                "villages": int(p["villages"] or 0),
                "rank": p["rank"],
                "score": score,
                "record_date": cur["record_date"] if cur else None,
                "day_rank": cur["rank"] if cur else None,
                "delta_1d": (score - int(d1["score"])) if d1 else None,
                "delta_1d_at": day_poll["polled_at"] if day_poll else None,
                "delta_7d": (score - int(d7["score"])) if d7 else None,
                "delta_7d_at": week_poll["polled_at"] if week_poll else None,
                "last_seen": p["last_seen"],
            }
        )
    return out


def _combined_delta(a: int | None, b: int | None) -> int | None:
    if a is None or b is None:
        return None
    return a + b


def combined_dashboard(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Per-player combined total: plundered record + gathered record."""
    loot_rows = dashboard(conn, "loot_res")
    scav_rows = {r["id"]: r for r in dashboard(conn, "scavenge")}
    out: list[dict[str, Any]] = []
    for loot in loot_rows:
        scav = scav_rows.get(loot["id"], {})
        scav_score = int(scav.get("score", 0))
        out.append(
            {
                "id": loot["id"],
                "name": loot["name"],
                "tribe": loot["tribe"],
                "points": loot["points"],
                "villages": loot["villages"],
                "rank": loot["rank"],
                "loot_res": loot["score"],
                "scavenge": scav_score,
                "combined": loot["score"] + scav_score,
                "loot_date": loot["record_date"],
                "scavenge_date": scav.get("record_date"),
                "delta_1d": _combined_delta(
                    loot["delta_1d"], scav.get("delta_1d")
                ),
                "delta_1d_at": loot.get("delta_1d_at"),
                "delta_7d": _combined_delta(
                    loot["delta_7d"], scav.get("delta_7d")
                ),
                "delta_7d_at": loot.get("delta_7d_at"),
                "last_seen": loot["last_seen"],
            }
        )
    return out


def metric_summary(conn: sqlite3.Connection, metric: str) -> dict[str, int]:
    latest = _state_map(conn, metric)
    return {
        "total": sum(int(r["score"]) for r in latest.values()),
        "tracked": sum(1 for r in latest.values() if int(r["score"]) > 0),
    }


def daily_totals(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Combine the latest records by the date each record was achieved.

    Each snapshot row is a player's best single day, so grouping by
    ``record_date`` gives the total value of records set on that date.
    """
    buckets: dict[str, dict[str, Any]] = {}
    for metric in METRICS:
        latest = _state_map(conn, metric)
        for player_id, row in latest.items():
            date = row["record_date"]
            if not date:
                continue
            bucket = buckets.setdefault(
                date,
                {"date": date, "loot_res": 0, "scavenge": 0, "players": set()},
            )
            bucket[metric] += int(row["score"])
            bucket["players"].add(player_id)

    out: list[dict[str, Any]] = []
    for date in sorted(buckets):
        bucket = buckets[date]
        loot = int(bucket["loot_res"])
        scavenge = int(bucket["scavenge"])
        out.append(
            {
                "date": date,
                "loot_res": loot,
                "scavenge": scavenge,
                "combined": loot + scavenge,
                "players": len(bucket["players"]),
            }
        )
    return out


def players_with_records(conn: sqlite3.Connection) -> int:
    ids: set[int] = set()
    for metric in METRICS:
        for player_id, row in _state_map(conn, metric).items():
            if row["record_date"]:
                ids.add(player_id)
    return len(ids)


def daily_players(
    conn: sqlite3.Connection, date: str | None = None
) -> list[dict[str, Any]]:
    """Per-player combined totals for one record date (or all dates)."""
    players = {int(r["id"]): dict(r) for r in conn.execute("SELECT * FROM players")}
    latest = {metric: _state_map(conn, metric) for metric in METRICS}
    all_ids = set(latest["loot_res"]) | set(latest["scavenge"])

    out: list[dict[str, Any]] = []
    for player_id in all_ids:
        player = players.get(player_id)
        if not player:
            continue
        loot = latest["loot_res"].get(player_id)
        scav = latest["scavenge"].get(player_id)
        loot_date = loot["record_date"] if loot else None
        scav_date = scav["record_date"] if scav else None

        if date:
            loot_score = int(loot["score"]) if loot and loot_date == date else 0
            scav_score = int(scav["score"]) if scav and scav_date == date else 0
        else:
            loot_score = int(loot["score"]) if loot else 0
            scav_score = int(scav["score"]) if scav else 0

        if loot_score == 0 and scav_score == 0:
            continue

        out.append(
            {
                "id": player_id,
                "name": player["name"],
                "tribe": player["tribe_tag"] or "",
                "points": int(player["points"] or 0),
                "loot_res": loot_score,
                "scavenge": scav_score,
                "combined": loot_score + scav_score,
                "loot_date": loot_date if loot_score else None,
                "scavenge_date": scav_date if scav_score else None,
            }
        )
    return out


def player_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM players").fetchone()[0])


def history(
    conn: sqlite3.Connection, player_id: int, metric: str, days: int = 90
) -> list[dict[str, Any]]:
    cutoff = iso_ago(days * 24)
    rows = conn.execute(
        """
        SELECT polled_at, score, record_date
        FROM snapshots
        WHERE player_id=? AND metric=? AND polled_at>=?
        ORDER BY polled_at ASC
        """,
        (player_id, metric, cutoff),
    )
    return [dict(r) for r in rows]


def get_player(conn: sqlite3.Connection, player_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM players WHERE id=?", (player_id,)).fetchone()
    return dict(row) if row else None


def player_snapshot(
    conn: sqlite3.Connection, player_id: int, metric: str
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT polled_at, score, record_date, rank
        FROM snapshots
        WHERE player_id=? AND metric=?
        ORDER BY polled_at DESC LIMIT 1
        """,
        (player_id, metric),
    ).fetchone()
    return dict(row) if row else None


def tribes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT tribe_tag AS tag, COUNT(*) AS players, SUM(points) AS points
        FROM players
        WHERE tribe_tag IS NOT NULL AND tribe_tag <> ''
        GROUP BY tribe_tag
        ORDER BY points DESC
        """
    )
    return [dict(r) for r in rows]


def all_metrics_for_player(
    conn: sqlite3.Connection, player_id: int
) -> dict[str, dict[str, Any] | None]:
    return {m: player_snapshot(conn, player_id, m) for m in METRICS}
