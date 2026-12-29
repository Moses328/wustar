"""SQLite persistence layer (`matches` & `odds_snapshots`) with anti-data-leakage guards and deduplication."""

from __future__ import annotations

import math
import sqlite3
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import INPLAY_STATUSES, PREMATCH_MARKET_TYPES
from .models import MatchRecord, OddsSnapshot

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS matches (
    match_id TEXT PRIMARY KEY CHECK (length(trim(match_id)) > 0),
    league TEXT NOT NULL CHECK (length(trim(league)) > 0),
    kickoff_time TEXT NOT NULL CHECK (length(trim(kickoff_time)) > 0),
    home_team TEXT NOT NULL CHECK (length(trim(home_team)) > 0),
    away_team TEXT NOT NULL CHECK (length(trim(away_team)) > 0),
    status TEXT NOT NULL CHECK (length(trim(status)) > 0),
    ht_score TEXT NOT NULL CHECK (length(trim(ht_score)) > 0),
    ft_score TEXT NOT NULL CHECK (length(trim(ft_score)) > 0)
);

CREATE INDEX IF NOT EXISTS idx_matches_kickoff_status
    ON matches (kickoff_time, status);

CREATE TABLE IF NOT EXISTS odds_snapshots (
    match_id TEXT NOT NULL CHECK (length(trim(match_id)) > 0),
    bookmaker TEXT NOT NULL CHECK (length(trim(bookmaker)) > 0),
    market_type TEXT NOT NULL CHECK (length(trim(market_type)) > 0),
    line TEXT NOT NULL CHECK (length(trim(line)) > 0),
    home_or_over_odds REAL NOT NULL CHECK (home_or_over_odds > 0),
    draw_odds REAL CHECK (draw_odds IS NULL OR draw_odds > 0),
    away_or_under_odds REAL NOT NULL CHECK (away_or_under_odds > 0),
    recorded_at TEXT NOT NULL CHECK (length(trim(recorded_at)) > 0),
    PRIMARY KEY (match_id, bookmaker, market_type, recorded_at),
    FOREIGN KEY (match_id) REFERENCES matches(match_id),
    CHECK (
        (market_type LIKE '1X2%' AND draw_odds IS NOT NULL)
        OR (market_type NOT LIKE '1X2%' AND draw_odds IS NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_odds_latest_lookup
    ON odds_snapshots (match_id, bookmaker, market_type, recorded_at DESC);
"""


@dataclass(slots=True)
class MatchWriteStats:
    inserted: int = 0
    updated: int = 0
    skipped_settled: int = 0
    skipped_unchanged: int = 0


@dataclass(slots=True)
class OddsWriteStats:
    inserted_new: int = 0
    inserted_changed: int = 0
    inserted_interval: int = 0
    skipped_duplicate: int = 0
    skipped_leakage_guard: int = 0
    skipped_missing_match: int = 0

    @property
    def total_inserted(self) -> int:
        return self.inserted_new + self.inserted_changed + self.inserted_interval


def _parse_iso_dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _odds_equal(
    line_a: str,
    home_a: float,
    draw_a: float | None,
    away_a: float,
    line_b: str,
    home_b: float,
    draw_b: float | None,
    away_b: float,
) -> bool:
    if line_a != line_b:
        return False
    if not math.isclose(home_a, home_b, rel_tol=0.0, abs_tol=1e-6):
        return False
    if not math.isclose(away_a, away_b, rel_tol=0.0, abs_tol=1e-6):
        return False
    if draw_a is None and draw_b is None:
        return True
    if draw_a is None or draw_b is None:
        return False
    return math.isclose(draw_a, draw_b, rel_tol=0.0, abs_tol=1e-6)


class SQLiteStorage:
    """Thread-safe SQLite storage managing `matches` and anti-leakage `odds_snapshots`."""

    def __init__(self, db_path: Path | str, lock: threading.Lock | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = lock or threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def upsert_matches(self, matches: Iterable[MatchRecord]) -> MatchWriteStats:
        """Insert new matches or update live/scheduled ones; never overwrite settled FT matches."""
        stats = MatchWriteStats()
        with self._lock, self._connect() as conn:
            cur = conn.cursor()
            for match in matches:
                row = cur.execute(
                    """
                    SELECT league, kickoff_time, home_team, away_team, status, ht_score, ft_score
                    FROM matches
                    WHERE match_id = ?
                    """,
                    (match.match_id,),
                ).fetchone()

                if row is None:
                    cur.execute(
                        """
                        INSERT INTO matches (
                            match_id, league, kickoff_time, home_team, away_team,
                            status, ht_score, ft_score
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            match.match_id,
                            match.league,
                            match.kickoff_time,
                            match.home_team,
                            match.away_team,
                            match.status,
                            match.ht_score,
                            match.ft_score,
                        ),
                    )
                    stats.inserted += 1
                    continue

                if row["status"] == "FT":
                    stats.skipped_settled += 1
                    continue

                existing_tuple = (
                    row["league"],
                    row["kickoff_time"],
                    row["home_team"],
                    row["away_team"],
                    row["status"],
                    row["ht_score"],
                    row["ft_score"],
                )
                incoming_tuple = (
                    match.league,
                    match.kickoff_time,
                    match.home_team,
                    match.away_team,
                    match.status,
                    match.ht_score,
                    match.ft_score,
                )
                if existing_tuple == incoming_tuple:
                    stats.skipped_unchanged += 1
                    continue

                cur.execute(
                    """
                    UPDATE matches
                    SET league = ?, kickoff_time = ?, home_team = ?, away_team = ?,
                        status = ?, ht_score = ?, ft_score = ?
                    WHERE match_id = ? AND status != 'FT'
                    """,
                    (
                        match.league,
                        match.kickoff_time,
                        match.home_team,
                        match.away_team,
                        match.status,
                        match.ht_score,
                        match.ft_score,
                        match.match_id,
                    ),
                )
                stats.updated += 1
            conn.commit()
        return stats

    def insert_odds_snapshots(
        self,
        snapshots: Iterable[OddsSnapshot],
        min_interval_seconds: int = 1800,
    ) -> OddsWriteStats:
        """
        Insert point-in-time odds snapshots enforcing anti-data-leakage and value/interval deduplication.
        """
        stats = OddsWriteStats()
        with self._lock, self._connect() as conn:
            cur = conn.cursor()
            match_cache: dict[str, tuple[str, datetime] | None] = {}

            for snap in snapshots:
                if snap.match_id not in match_cache:
                    m_row = cur.execute(
                        "SELECT status, kickoff_time FROM matches WHERE match_id = ?",
                        (snap.match_id,),
                    ).fetchone()
                    match_cache[snap.match_id] = (
                        (m_row["status"], _parse_iso_dt(m_row["kickoff_time"]))
                        if m_row is not None
                        else None
                    )

                match_meta = match_cache[snap.match_id]
                if match_meta is None:
                    stats.skipped_missing_match += 1
                    continue

                match_status, kickoff_dt = match_meta
                recorded_dt = _parse_iso_dt(snap.recorded_at)

                if snap.market_type in PREMATCH_MARKET_TYPES:
                    if match_status != "SCHEDULED" or recorded_dt >= kickoff_dt:
                        stats.skipped_leakage_guard += 1
                        continue
                elif snap.market_type.endswith("_INPLAY"):
                    if match_status not in INPLAY_STATUSES:
                        stats.skipped_leakage_guard += 1
                        continue

                prev = cur.execute(
                    """
                    SELECT line, home_or_over_odds, draw_odds, away_or_under_odds, recorded_at
                    FROM odds_snapshots
                    WHERE match_id = ? AND bookmaker = ? AND market_type = ?
                    ORDER BY recorded_at DESC
                    LIMIT 1
                    """,
                    (snap.match_id, snap.bookmaker, snap.market_type),
                ).fetchone()

                insert_reason: str | None = None
                if prev is None:
                    insert_reason = "new"
                else:
                    if snap.recorded_at == prev["recorded_at"]:
                        stats.skipped_duplicate += 1
                        continue

                    same_values = _odds_equal(
                        snap.line,
                        snap.home_or_over_odds,
                        snap.draw_odds,
                        snap.away_or_under_odds,
                        prev["line"],
                        float(prev["home_or_over_odds"]),
                        float(prev["draw_odds"]) if prev["draw_odds"] is not None else None,
                        float(prev["away_or_under_odds"]),
                    )
                    if not same_values:
                        insert_reason = "changed"
                    else:
                        prev_dt = _parse_iso_dt(prev["recorded_at"])
                        elapsed = (recorded_dt - prev_dt).total_seconds()
                        if elapsed >= min_interval_seconds:
                            insert_reason = "interval"
                        else:
                            stats.skipped_duplicate += 1
                            continue

                cur.execute(
                    """
                    INSERT INTO odds_snapshots (
                        match_id, bookmaker, market_type, line,
                        home_or_over_odds, draw_odds, away_or_under_odds, recorded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snap.match_id,
                        snap.bookmaker,
                        snap.market_type,
                        snap.line,
                        round(snap.home_or_over_odds, 4),
                        round(snap.draw_odds, 4) if snap.draw_odds is not None else None,
                        round(snap.away_or_under_odds, 4),
                        snap.recorded_at,
                    ),
                )
                if insert_reason == "new":
                    stats.inserted_new += 1
                elif insert_reason == "changed":
                    stats.inserted_changed += 1
                else:
                    stats.inserted_interval += 1

            conn.commit()
        return stats

    def get_match_snapshots(self, match_id: str, limit: int = 120) -> list[dict[str, Any]]:
        """Return recent anti-leakage `odds_snapshots` rows for a specific match."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT match_id, bookmaker, market_type, line,
                       home_or_over_odds, draw_odds, away_or_under_odds, recorded_at
                FROM odds_snapshots
                WHERE match_id = ?
                ORDER BY recorded_at DESC, bookmaker ASC, market_type ASC
                LIMIT ?
                """,
                (match_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_db_summary(self) -> dict[str, Any]:
        """Return overall counts for `matches` and `odds_snapshots` tables."""
        with self._lock, self._connect() as conn:
            total_matches = conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
            by_status = {
                r["status"]: r["cnt"]
                for r in conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM matches GROUP BY status"
                ).fetchall()
            }
            total_snapshots = conn.execute("SELECT COUNT(*) FROM odds_snapshots").fetchone()[0]
            bookmaker_counts = {
                r["bookmaker"]: r["cnt"]
                for r in conn.execute(
                    "SELECT bookmaker, COUNT(*) AS cnt FROM odds_snapshots GROUP BY bookmaker ORDER BY cnt DESC"
                ).fetchall()
            }
            return {
                "total_matches": total_matches,
                "matches_by_status": by_status,
                "total_odds_snapshots": total_snapshots,
                "snapshots_by_bookmaker": bookmaker_counts,
            }
