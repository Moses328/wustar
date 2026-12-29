"""Typed immutable data models for normalized football matches and odds snapshots."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MatchRecord:
    """Normalized match metadata and score state for the `matches` SQLite table."""

    match_id: str
    league: str
    kickoff_time: str  # ISO-8601 with explicit +08:00 offset: YYYY-MM-DD HH:MM:SS+08:00
    home_team: str
    away_team: str
    status: str        # SCHEDULED, 1H, HT, 2H, ET, PEN, FT, POSTPONED, etc.
    ht_score: str      # e.g. '1-0', or '-' when not yet available
    ft_score: str      # e.g. '2-1', or '-' when not yet available


@dataclass(frozen=True, slots=True)
class OddsSnapshot:
    """Normalized point-in-time odds snapshot for the `odds_snapshots` SQLite table."""

    match_id: str
    bookmaker: str
    market_type: str              # 'AH', '1X2', 'OU' (or '*_INPLAY' when explicitly enabled)
    line: str                     # e.g. '0.5', '-0.25', '2.75', or '-' for 1X2
    home_or_over_odds: float
    draw_odds: float | None       # Populated for 1X2; None for 2-way AH / OU markets
    away_or_under_odds: float
    recorded_at: str              # ISO-8601 with explicit +08:00 offset
