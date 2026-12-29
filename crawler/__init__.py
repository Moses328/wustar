"""Modular Titan007 match results and multi-bookmaker odds crawler package for Yuce."""

from .config import BOOKMAKERS, DEFAULT_BOOKMAKER_IDS, HK_TZ, ScraperConfig
from .fetcher import FetchError, TitanFetcher, decode_response_bytes
from .models import MatchRecord, OddsSnapshot
from .parser import (
    build_hkjc_snapshot,
    clean_text,
    format_hk_datetime,
    parse_archive_html_matches,
    parse_bfdata_matches,
    parse_goal_xml_odds,
)
from .storage import MatchWriteStats, OddsWriteStats, SQLiteStorage

__all__ = [
    "BOOKMAKERS",
    "DEFAULT_BOOKMAKER_IDS",
    "HK_TZ",
    "ScraperConfig",
    "FetchError",
    "TitanFetcher",
    "decode_response_bytes",
    "MatchRecord",
    "OddsSnapshot",
    "build_hkjc_snapshot",
    "clean_text",
    "format_hk_datetime",
    "parse_archive_html_matches",
    "parse_bfdata_matches",
    "parse_goal_xml_odds",
    "MatchWriteStats",
    "OddsWriteStats",
    "SQLiteStorage",
]
