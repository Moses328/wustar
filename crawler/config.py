"""Configuration constants, endpoints, headers, and bookmaker mappings for Yuce crawler."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta, timezone
from pathlib import Path

HK_TZ = timezone(timedelta(hours=8))
PROJECT_ROOT = Path(__file__).resolve().parent.parent

BASE_LIVE_SITE = "https://live.titan007.com"
BASE_STATIC_API = "https://livestatic.titan007.com"
BASE_ARCHIVE_SITE = "https://bf.titan007.com"

# Primary static CDN feeds (UTF-8)
BFDATA_ENDPOINT = f"{BASE_STATIC_API}/vbsxml/bfdata_ut.js"
BFDATA_FALLBACK_ENDPOINT = f"{BASE_ARCHIVE_SITE}/vbsxml/bfdata_ut.js"

SB_ODDS_ENDPOINT = f"{BASE_STATIC_API}/vbsxml/sbOddsData.js"
SB_CORNER_ENDPOINT = f"{BASE_STATIC_API}/vbsxml/sbCorner.js"
CH_SB_ODDS_ENDPOINT = f"{BASE_STATIC_API}/vbsxml/ch_sbOdds.xml"
CHANGE2_UT_ENDPOINT = f"{BASE_STATIC_API}/vbsxml/change2_ut.xml"
CH_SB_CORNER_ENDPOINT = f"{BASE_STATIC_API}/vbsxml/ch_sbCorner.xml"

GOAL_XML_TEMPLATE = f"{BASE_STATIC_API}/vbsxml/goal{{company_id}}.xml"
CROWN_GOAL_XML_ENDPOINT = f"{BASE_STATIC_API}/vbsxml/goalBf3.xml"

# Optional historical finished / future schedule HTML archives (GB18030/GB2312)
ARCHIVE_OVER_TEMPLATE = f"{BASE_ARCHIVE_SITE}/football/Over_{{yyyymmdd}}.htm"
ARCHIVE_NEXT_TEMPLATE = f"{BASE_ARCHIVE_SITE}/football/Next_{{yyyymmdd}}.htm"

# Official Titan007 companyID -> canonical bookmaker name
BOOKMAKERS: dict[int, str] = {
    1: "Macauslot",
    3: "Crown",
    4: "Ladbrokes",
    8: "Bet365",
    12: "Easybets",
    14: "Vcbet",
    17: "M88",
    22: "10BET",
    24: "12BET",
    31: "Sbobet",
    35: "Wewbet",
    42: "18Bet",
}

DEFAULT_BOOKMAKER_IDS: tuple[int, ...] = (3, 8, 1, 31, 4, 12, 14, 22, 35, 42)

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-HK,zh-TW;q=0.9,zh-CN;q=0.8,en-US;q=0.7,en;q=0.6",
    "Referer": f"{BASE_LIVE_SITE}/",
    "Origin": BASE_LIVE_SITE,
    "Connection": "keep-alive",
}

MATCH_STATE_MAP: dict[int, str] = {
    -14: "POSTPONED",
    -13: "INTERRUPTED",
    -12: "ABANDONED",
    -11: "TBD",
    -10: "CANCELLED",
    -1: "FT",
    0: "SCHEDULED",
    1: "1H",
    2: "HT",
    3: "2H",
    4: "ET",
    5: "PEN",
}

INPLAY_STATUSES: frozenset[str] = frozenset({"1H", "HT", "2H", "ET", "PEN"})
PREMATCH_MARKET_TYPES: frozenset[str] = frozenset({"AH", "1X2", "OU"})


@dataclass(slots=True)
class ScraperConfig:
    """Runtime configuration for the Titan007 crawler."""

    db_path: Path = field(default_factory=lambda: PROJECT_ROOT / "data" / "yuce_odds.db")
    log_path: Path = field(default_factory=lambda: PROJECT_ROOT / "logs" / "scraper.log")
    bookmaker_ids: tuple[int, ...] = DEFAULT_BOOKMAKER_IDS
    polite_delay_enabled: bool = True
    min_delay_seconds: float = 1.5
    max_delay_seconds: float = 4.0
    request_timeout_seconds: float = 10.0
    max_retries: int = 3
    backoff_base_seconds: float = 1.8
    backoff_max_seconds: float = 45.0
    min_snapshot_interval_seconds: int = 1800
    include_inplay_odds: bool = False
    prefer_traditional_chinese: bool = True
    headers: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_HEADERS))
