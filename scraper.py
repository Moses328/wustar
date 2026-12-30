#!/usr/bin/env python3
"""
Titan007 (球探體育) + HKJC (香港賽馬會) Real-Time Scraper & Continuous Water-Level Tracker
Scrapes live outer-market matches, opening-to-live Asian Handicap / 1X2 / Over-Under / Corner
water levels, multi-bookmaker feeds (Crown, Bet365, Macauslot, SBO, Ladbrokes, Easybets, HKJC),
recent form & H2H panlu records, tactical pitch lineups, player market values, injuries, and tech stats.
"""

import argparse
import concurrent.futures
import datetime
import html as html_lib
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from crawler import (
    BOOKMAKERS,
    HK_TZ,
    FetchError,
    MatchRecord,
    OddsSnapshot,
    ScraperConfig,
    SQLiteStorage,
    TitanFetcher,
    build_hkjc_snapshot,
    clean_text,
    parse_archive_html_matches,
    parse_bfdata_matches,
    parse_goal_xml_odds,
)
from crawler.config import (
    CHANGE2_UT_ENDPOINT,
    CH_SB_CORNER_ENDPOINT,
    CH_SB_ODDS_ENDPOINT,
    SB_CORNER_ENDPOINT,
    SB_ODDS_ENDPOINT,
)
from crawler.parser import parse_kickoff_iso
from predictor import compute_prediction, format_handicap_cn, format_ou_cn

logger = logging.getLogger("yuce.scraper")

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT_DIR, "data")
LOG_DIR = os.path.join(ROOT_DIR, "logs")
DB_PATH = os.path.join(DATA_DIR, "yuce_odds.db")
LOG_PATH = os.path.join(LOG_DIR, "scraper.log")

BOOKMAKER_XML_MAP = {
    "crown": (3, "皇冠 Crown", "Crown"),
    "bet365": (8, "Bet365", "Bet365"),
    "macauslot": (1, "澳彩 Macauslot", "Macauslot"),
    "sbo": (31, "利記 SBOBET", "Sbobet"),
    "ladbrokes": (4, "立博 Ladbrokes", "Ladbrokes"),
    "easybets": (12, "易勝博 Easybets", "Easybets"),
    "vcbet": (14, "韋德 VCbet", "Vcbet"),
    "tenbet": (22, "10BET", "10BET"),
    "yinghe": (35, "盈禾 Yinghe", "Wewbet"),
    "eighteenbet": (42, "18Bet", "18Bet"),
}

FOCUS_LEAGUE_KEYWORDS = (
    "英超", "英冠", "英甲", "英乙", "葡超", "澳超", "意甲", "西甲", "德甲", "法甲",
    "歐聯", "歐霸", "亞冠", "日職", "韓職", "沙地聯", "阿聯酋超", "比甲", "蘇超", "荷甲", "土超",
)

# Simplified -> Traditional HK football terminology converter
TERM_S2HK = [
    ("预计阵容", "預計陣容"),
    ("首发阵容", "首發陣容"),
    ("主教练", "主教練"),
    ("红牌禁赛", "紅牌禁賽"),
    ("黄牌禁赛", "黃牌禁賽"),
    ("累计黄牌停赛", "累計黃牌停賽"),
    ("停赛", "停賽"),
    ("肌肉损伤", "肌肉損傷"),
    ("腿筋受伤", "腿筋受傷"),
    ("膝盖受伤", "膝蓋受傷"),
    ("脚踝受伤", "腳踝受傷"),
    ("腹股沟受伤", "腹股溝受傷"),
    ("小腿受伤", "小腿受傷"),
    ("大腿受伤", "大腿受傷"),
    ("背部受伤", "背部受傷"),
    ("肩部受伤", "肩部受傷"),
    ("手臂骨折", "手臂骨折"),
    ("十字韧带撕裂", "十字韌帶撕裂"),
    ("脑震荡", "腦震盪"),
    ("身体不适", "身體不適"),
    ("生病", "患病"),
    ("受伤", "受傷"),
    ("伤病", "傷病"),
    ("替补", "後備"),
    ("伤停", "傷停"),
    ("进球", "入球"),
    ("失球", "失球"),
    ("被射门", "被射門"),
    ("射门", "射門"),
    ("射正", "射中目標"),
    ("进攻", "進攻"),
    ("危险进攻", "危險進攻"),
    ("控球率", "控球率"),
    ("黄牌", "黃牌"),
    ("红牌", "紅牌"),
    ("点球", "十二碼"),
    ("乌龙", "烏龍球"),
    ("万欧元", "萬歐元"),
    ("英格兰", "英格蘭"),
    ("苏格兰", "蘇格蘭"),
    ("威尔士", "威爾斯"),
    ("爱尔兰", "愛爾蘭"),
    ("北爱尔兰", "北愛爾蘭"),
    ("葡萄牙", "葡萄牙"),
    ("西班牙", "西班牙"),
    ("法国", "法國"),
    ("德国", "德國"),
    ("意大利", "意大利"),
    ("荷兰", "荷蘭"),
    ("比利时", "比利時"),
    ("澳大利亚", "澳洲"),
    ("阿根廷", "阿根廷"),
    ("巴西", "巴西"),
    ("尼日利亚", "尼日利亞"),
    ("科特迪瓦", "科特迪瓦"),
    ("加纳", "加納"),
    ("美国", "美國"),
    ("丹麦", "丹麥"),
    ("瑞典", "瑞典"),
    ("挪威", "挪威"),
    ("瑞士", "瑞士"),
    ("奥地利", "奧地利"),
    ("克罗地亚", "克羅地亞"),
    ("塞尔维亚", "塞爾維亞"),
    ("波兰", "波蘭"),
    ("乌克兰", "烏克蘭"),
    ("土耳其", "土耳其"),
    ("韩国", "南韓"),
    ("沙特阿拉伯", "沙地阿拉伯"),
    ("阿联酋", "阿聯酋"),
    ("伊朗", "伊朗"),
]


def configure_scraper_logging(log_path: str = LOG_PATH, verbose_console: bool = False) -> None:
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    root_logger = logging.getLogger()
    if not any(isinstance(h, logging.FileHandler) for h in root_logger.handlers):
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setLevel(logging.INFO)
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s - %(message)s"))
        root_logger.addHandler(fh)
    if verbose_console and not any(
        isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
        for h in root_logger.handlers
    ):
        sh = logging.StreamHandler(sys.stdout)
        sh.setLevel(logging.INFO)
        sh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s - %(message)s"))
        root_logger.addHandler(sh)
    root_logger.setLevel(logging.INFO)


def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return round(float(val), 3)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


class Titan007Engine:
    def __init__(
        self,
        config: Optional[ScraperConfig] = None,
        polite_delay: bool = False,
    ) -> None:
        os.makedirs(DATA_DIR, exist_ok=True)
        os.makedirs(LOG_DIR, exist_ok=True)
        configure_scraper_logging(LOG_PATH, verbose_console=polite_delay)

        self.config = config or ScraperConfig(
            db_path=Path(DB_PATH),
            log_path=Path(LOG_PATH),
            polite_delay_enabled=polite_delay,
        )
        self.db_path = str(self.config.db_path)
        self._db_lock = threading.Lock()
        self._state_lock = threading.RLock()

        self.fetcher = TitanFetcher(self.config)
        self.storage = SQLiteStorage(self.config.db_path, lock=self._db_lock)
        self._init_db()

        self.simp_to_hk: Dict[str, str] = {}
        self.matches: Dict[str, Dict[str, Any]] = {}
        self._match_records: Dict[str, MatchRecord] = {}
        self.match_order: List[str] = []
        self.match_date_label: str = ""
        self.last_sync_epoch: float = 0.0
        self.last_sync_iso: str = ""
        self.sync_count: int = 0
        self.recent_changes: List[Dict[str, Any]] = []
        self.last_db_write_summary: Dict[str, int] = {}

        # Per-match 1x2d header cache: match_id -> (fetched_ts, parsed_dict)
        self._1x2_header_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._load_persisted_hkjc_cache()
        # Per-match deep detail cache: match_id -> (fetched_ts, detail_dict)
        self._detail_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        # Last known live water state for change detection
        self._prev_waters: Dict[str, Tuple[Any, ...]] = {}
        # SSE subscribers
        self._subscribers: List[Any] = []

    def _get_text(
        self,
        url: str,
        timeout: float = 8.0,
        extra_headers: Optional[Dict[str, str]] = None,
        force_encoding: Optional[str] = None,
        max_retries: Optional[int] = None,
    ) -> str:
        return self.fetcher.get_text(
            url,
            timeout=timeout,
            extra_headers=extra_headers,
            force_encoding=force_encoding,
            max_retries=max_retries,
        )

    def _init_db(self) -> None:
        with self._db_lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA busy_timeout = 5000;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS odds_ticks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        match_id TEXT NOT NULL,
                        epoch_ms INTEGER NOT NULL,
                        time_label TEXT NOT NULL,
                        market TEXT NOT NULL,
                        bookmaker TEXT NOT NULL,
                        v1 REAL,
                        line REAL,
                        v2 REAL,
                        stage TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_ticks_match ON odds_ticks(match_id, market, bookmaker, epoch_ms)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS hkjc_header_cache (
                        match_id TEXT PRIMARY KEY,
                        fetched_ts REAL NOT NULL,
                        payload_json TEXT NOT NULL
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def _load_persisted_hkjc_cache(self) -> None:
        with self._db_lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                cur = conn.execute("SELECT match_id, fetched_ts, payload_json FROM hkjc_header_cache")
                for mid, fts, pjson in cur.fetchall():
                    try:
                        self._1x2_header_cache[mid] = (float(fts), json.loads(pjson))
                    except Exception:
                        pass
            finally:
                conn.close()

    def to_hk(self, text: str) -> str:
        if not text:
            return ""
        out = html_lib.unescape(text).strip()
        # Apply learned team/league Simplified -> HK Cantonese mappings first
        for sc, hk in sorted(self.simp_to_hk.items(), key=lambda x: -len(x[0])):
            if sc and hk and sc != hk and sc in out:
                out = out.replace(sc, hk)
        for sc, hk in TERM_S2HK:
            if sc in out:
                out = out.replace(sc, hk)
        return out

    @staticmethod
    def _hkt_now() -> datetime.datetime:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))

    def _compute_status_info(
        self,
        status_code: int,
        ts_field: str,
        kickoff_hm: str,
        date_md: str = "",
        year_str: str = "",
    ) -> Dict[str, Any]:
        status_map = {
            0: ("upcoming", "未開賽"),
            1: ("live", "上半場"),
            2: ("live", "中場"),
            3: ("live", "下半場"),
            4: ("live", "加時"),
            5: ("live", "十二碼"),
            -1: ("finished", "完場"),
            -10: ("postponed", "取消"),
            -11: ("postponed", "待定"),
            -12: ("postponed", "腰斬"),
            -13: ("postponed", "中斷"),
            -14: ("postponed", "推遲"),
        }
        group, label = status_map.get(status_code, ("upcoming", "未開賽"))
        minute_str = ""
        kickoff_iso = parse_kickoff_iso(kickoff_hm, date_md, year_str, ts_field)
        try:
            kickoff_epoch = int(datetime.datetime.fromisoformat(kickoff_iso).timestamp())
        except ValueError:
            kickoff_epoch = 0

        if ts_field:
            parts = [p.strip() for p in ts_field.split(",")]
            if len(parts) >= 6:
                try:
                    yr = int(parts[0])
                    # Titan007 bfdata uses JS 0-indexed month (11 = December) for half-start clock
                    mo_raw = int(parts[1])
                    mo = mo_raw + 1 if 0 <= mo_raw <= 11 else max(1, min(12, mo_raw))
                    dy, hh, mm, ss = int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])
                    dt = datetime.datetime(yr, mo, dy, hh, mm, ss, tzinfo=HK_TZ)
                    if not kickoff_epoch:
                        kickoff_epoch = int(dt.timestamp())
                    now_hk = self._hkt_now()
                    elapsed_min = int((now_hk - dt).total_seconds() // 60)
                    if status_code == 1:
                        m = max(1, elapsed_min + 1)
                        minute_str = "45+'" if m > 45 else f"{m}'"
                        label = f"上半場 {minute_str}"
                    elif status_code == 2:
                        minute_str = "HT"
                        label = "半場休息"
                    elif status_code == 3:
                        m = max(46, elapsed_min + 46)
                        minute_str = "90+'" if m > 90 else f"{m}'"
                        label = f"下半場 {minute_str}"
                    elif status_code == 4:
                        minute_str = "ET"
                except ValueError:
                    pass

        return {
            "code": status_code,
            "group": group,
            "label": label,
            "minute": minute_str,
            "kickoff_hm": kickoff_hm,
            "kickoff_iso": kickoff_iso,
            "kickoff_epoch": kickoff_epoch,
        }

    # ------------------------------------------------------------------
    # 1. BULK DAILY OUTER-MARKET SCRAPER (bfdata_ut.js + sbOdds + goal XMLs + sbCorner)
    # ------------------------------------------------------------------
    def _fetch_bfdata(self) -> Tuple[str, List[Dict[str, Any]], List[MatchRecord]]:
        txt = self.fetcher.fetch_live_matches_js()
        normalized_records = parse_bfdata_matches(txt, prefer_traditional=True)

        m_date = re.search(r'var\s+matchdate="([^"]+)"', txt)
        date_label = m_date.group(1) if m_date else self._hkt_now().strftime("%m月%d日")

        rows = re.findall(r'A\[\d+\]="([^"]+)"', txt)
        parsed: List[Dict[str, Any]] = []

        for row in rows:
            cols = row.split("^")
            if len(cols) < 39:
                continue
            mid = cols[0].strip()
            if not mid.isdigit() or mid == "0":
                continue

            lg_cn = clean_text(cols[2])
            lg_hk = clean_text(cols[3]) or lg_cn
            lg_en = clean_text(cols[4])

            home_cn = clean_text(cols[5])
            home_hk = clean_text(cols[6]) or home_cn
            home_en = clean_text(cols[7])

            away_cn = clean_text(cols[8])
            away_hk = clean_text(cols[9]) or away_cn
            away_en = clean_text(cols[10])

            # Register Simplified -> HK Cantonese mappings
            if lg_cn and lg_hk:
                self.simp_to_hk[lg_cn] = lg_hk
            if home_cn and home_hk:
                self.simp_to_hk[home_cn] = home_hk
            if away_cn and away_hk:
                self.simp_to_hk[away_cn] = away_hk

            status_code = _safe_int(cols[13], 0)
            date_md = cols[36].strip() if len(cols) > 36 else ""
            year_str = cols[43].strip() if len(cols) > 43 else ""
            st_info = self._compute_status_info(
                status_code,
                cols[12],
                cols[11].strip(),
                date_md=date_md,
                year_str=year_str,
            )

            home_rank = re.sub(r"[^0-9]", "", cols[22]) if len(cols) > 22 else ""
            away_rank = re.sub(r"[^0-9]", "", cols[23]) if len(cols) > 23 else ""

            parsed.append(
                {
                    "id": mid,
                    "league_color": cols[1].strip() or "#0ea5e9",
                    "league_cn": lg_cn,
                    "league_hk": lg_hk,
                    "league_en": lg_en,
                    "home_cn": home_cn,
                    "home_hk": home_hk,
                    "home_en": home_en,
                    "away_cn": away_cn,
                    "away_hk": away_hk,
                    "away_en": away_en,
                    "home_team_id": cols[37].strip() if len(cols) > 37 else "",
                    "away_team_id": cols[38].strip() if len(cols) > 38 else "",
                    "date_md": date_md,
                    "year": year_str,
                    "kickoff": cols[11].strip(),
                    "kickoff_iso": st_info["kickoff_iso"],
                    "status": st_info,
                    "home_score": _safe_int(cols[14], 0) if status_code not in (0, -10, -11, -14) else None,
                    "away_score": _safe_int(cols[15], 0) if status_code not in (0, -10, -11, -14) else None,
                    "ht_score": f"{cols[16]}-{cols[17]}" if (cols[16] != "" and cols[17] != "") else "",
                    "home_red": _safe_int(cols[18], 0),
                    "away_red": _safe_int(cols[19], 0),
                    "home_yellow": _safe_int(cols[20], 0),
                    "away_yellow": _safe_int(cols[21], 0),
                    "home_rank": home_rank,
                    "away_rank": away_rank,
                    "home_corner": _safe_int(cols[48], 0) if len(cols) > 49 and cols[48] != "" else None,
                    "away_corner": _safe_int(cols[49], 0) if len(cols) > 49 and cols[49] != "" else None,
                    "has_lineup_flag": (len(cols) > 51 and cols[51] == "1"),
                    "bf_ah_hint": _safe_float(cols[29]) if len(cols) > 29 else None,
                    "bf_ou_hint": _safe_float(cols[46]) if len(cols) > 46 else None,
                }
            )

        # Titan007 bfdata_ut.js rolls over at 11:00 HKT; merge today's HKT schedule from m.titan007.com/schedule.htm
        # so early-morning snapshots already include all of today's upcoming matches (e.g. 12-30 13:50).
        today_hkt = self._hkt_now()
        today_ymd = today_hkt.strftime("%Y-%m-%d")
        today_label = f"{today_hkt.month}月{today_hkt.day}日"
        seen_ids = {m["id"] for m in parsed}
        extra = self._fetch_mobile_schedule_for_date(today_ymd)
        added_today = 0
        for item in extra:
            if item["id"] not in seen_ids:
                parsed.append(item)
                seen_ids.add(item["id"])
                added_today += 1
        if added_today > 0 and date_label != today_label:
            date_label = today_label

        return date_label, parsed, normalized_records

    def _fetch_mobile_schedule_for_date(self, date_ymd: str) -> List[Dict[str, Any]]:
        """Fetch full calendar-day schedule (leagues + matches) from m.titan007.com/schedule.htm."""
        out: List[Dict[str, Any]] = []
        try:
            url = f"https://m.titan007.com/schedule.htm?date={date_ymd}"
            txt = self.fetcher.get_text(
                url,
                extra_headers={
                    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
                    "Referer": "https://m.titan007.com/",
                },
                timeout=8.5,
            )
            m_sc = re.search(r'var\s+sclassDataStr\s*=\s*"([^"]*)"', txt)
            m_sd = re.search(r'var\s+scheduleDataStr\s*=\s*"([^"]*)"', txt)
            if not m_sd:
                return out

            league_map: Dict[str, Tuple[str, str]] = {}
            if m_sc:
                for seg in m_sc.group(1).split("!"):
                    sc = seg.split("^")
                    if len(sc) >= 5 and sc[1].strip():
                        league_map[sc[1].strip()] = (sc[0].strip(), sc[4].strip() or "#0ea5e9")

            tz_hk = datetime.timezone(datetime.timedelta(hours=8))
            for seg in m_sd.group(1).split("!"):
                c = seg.split("^")
                if len(c) < 15:
                    continue
                mid = c[0].strip()
                if not mid.isdigit() or mid == "0":
                    continue
                lg_id = c[1].strip()
                lg_cn, lg_color = league_map.get(lg_id, ("外圍聯賽", "#0ea5e9"))
                lg_hk = self.to_hk(lg_cn) or lg_cn

                status_code = _safe_int(c[2], 0)
                dt_raw = c[3].strip()  # YYYYMMDDHHMMSS
                kickoff_hm = ""
                kickoff_iso = ""
                kickoff_epoch = 0
                date_md = date_ymd[5:]
                year_str = date_ymd[:4]
                if len(dt_raw) >= 12 and dt_raw[:12].isdigit():
                    try:
                        yr = int(dt_raw[0:4])
                        mo = int(dt_raw[4:6])
                        dy = int(dt_raw[6:8])
                        hh = int(dt_raw[8:10])
                        mm = int(dt_raw[10:12])
                        ss = int(dt_raw[12:14]) if len(dt_raw) >= 14 and dt_raw[12:14].isdigit() else 0
                        dt = datetime.datetime(yr, mo, dy, hh, mm, ss, tzinfo=tz_hk)
                        kickoff_hm = f"{hh:02d}:{mm:02d}"
                        kickoff_iso = dt.isoformat()
                        kickoff_epoch = int(dt.timestamp())
                        date_md = f"{mo:02d}-{dy:02d}"
                        year_str = str(yr)
                    except ValueError:
                        pass

                home_cn = re.sub(r"<[^>]+>", "", c[5]).strip()
                away_cn = re.sub(r"<[^>]+>", "", c[6]).strip()
                if not home_cn or not away_cn:
                    continue
                home_hk = self.to_hk(home_cn) or home_cn
                away_hk = self.to_hk(away_cn) or away_cn

                st_info = {
                    "code": status_code,
                    "group": "upcoming" if status_code == 0 else ("finished" if status_code == -1 else ("live" if status_code > 0 else "postponed")),
                    "label": "未開賽" if status_code == 0 else ("完場" if status_code == -1 else "進行中"),
                    "minute": "",
                    "kickoff_hm": kickoff_hm,
                    "kickoff_iso": kickoff_iso,
                    "kickoff_epoch": kickoff_epoch,
                }
                home_rank = re.sub(r"[^0-9]", "", c[19]) if len(c) > 19 else ""
                away_rank = re.sub(r"[^0-9]", "", c[20]) if len(c) > 20 else ""
                bf_ah_hint = _safe_float(c[24]) if len(c) > 24 else None
                bf_ou_hint = _safe_float(c[27]) if len(c) > 27 else None

                out.append(
                    {
                        "id": mid,
                        "league_color": lg_color,
                        "league_cn": lg_cn,
                        "league_hk": lg_hk,
                        "league_en": "",
                        "home_cn": home_cn,
                        "home_hk": home_hk,
                        "home_en": "",
                        "away_cn": away_cn,
                        "away_hk": away_hk,
                        "away_en": "",
                        "home_team_id": "",
                        "away_team_id": "",
                        "date_md": date_md,
                        "year": year_str,
                        "kickoff": kickoff_hm,
                        "kickoff_iso": kickoff_iso,
                        "status": st_info,
                        "home_score": _safe_int(c[7], 0) if status_code not in (0, -10, -11, -14) else None,
                        "away_score": _safe_int(c[8], 0) if status_code not in (0, -10, -11, -14) else None,
                        "ht_score": f"{c[9]}-{c[10]}" if (status_code not in (0, -10, -11, -14) and c[9] != "" and c[10] != "") else "",
                        "home_red": _safe_int(c[11], 0) if len(c) > 11 else 0,
                        "away_red": _safe_int(c[12], 0) if len(c) > 12 else 0,
                        "home_yellow": _safe_int(c[13], 0) if len(c) > 13 else 0,
                        "away_yellow": _safe_int(c[14], 0) if len(c) > 14 else 0,
                        "home_rank": home_rank,
                        "away_rank": away_rank,
                        "home_corner": None,
                        "away_corner": None,
                        "has_lineup_flag": False,
                        "bf_ah_hint": bf_ah_hint,
                        "bf_ou_hint": bf_ou_hint,
                    }
                )
        except Exception as exc:
            logger.warning("Failed to fetch mobile schedule for %s: %s", date_ymd, exc)
        return out

    def _fetch_sb_odds(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        try:
            txt = self.fetcher.get_text(
                SB_ODDS_ENDPOINT,
                params=self.fetcher.cache_buster(),
                timeout=8.5,
            )
        except FetchError as exc:
            logger.warning("Failed to fetch sbOddsData.js: %s", exc)
            return out

        for m in re.finditer(r"sData\[(\d+)\]\s*=\s*(\[\[.*?\]\]);", txt):
            mid = m.group(1)
            arr_txt = re.sub(r",(?!\s*[\[\d\-])", ",null", m.group(2))
            arr_txt = arr_txt.replace("[,", "[null,").replace(",]", ",null]")
            try:
                arr = json.loads(arr_txt)
            except json.JSONDecodeError:
                continue

            def seg(idx: int) -> List[Optional[float]]:
                if idx < len(arr) and isinstance(arr[idx], list):
                    return [_safe_float(v) for v in arr[idx]]
                return []

            ah_s = seg(0)
            eu_s = seg(1)
            ou_s = seg(2)
            ht_ah = seg(3)
            ht_ou = seg(4)

            ah_obj = {
                "open_home": ah_s[0] if len(ah_s) > 0 else None,
                "open_line": ah_s[1] if len(ah_s) > 1 else None,
                "open_away": ah_s[2] if len(ah_s) > 2 else None,
                "live_home": ah_s[3] if len(ah_s) > 3 else None,
                "live_line": ah_s[4] if len(ah_s) > 4 else None,
                "live_away": ah_s[5] if len(ah_s) > 5 else None,
                "run_home": ah_s[6] if len(ah_s) > 6 else None,
                "run_line": ah_s[7] if len(ah_s) > 7 else None,
                "run_away": ah_s[8] if len(ah_s) > 8 else None,
            }
            ah_obj["open_line_cn"] = format_handicap_cn(ah_obj["open_line"])
            ah_obj["live_line_cn"] = format_handicap_cn(ah_obj["live_line"])
            ah_obj["run_line_cn"] = format_handicap_cn(ah_obj["run_line"])

            eu_open = [eu_s[0], eu_s[1], eu_s[2]] if len(eu_s) >= 3 and all(eu_s[:3]) else None
            eu_live = [eu_s[3], eu_s[4], eu_s[5]] if len(eu_s) >= 6 and all(eu_s[3:6]) else eu_open
            eu_run = [eu_s[6], eu_s[7], eu_s[8]] if len(eu_s) >= 9 and all(eu_s[6:9]) else None

            ou_obj = {
                "open_over": ou_s[0] if len(ou_s) > 0 else None,
                "open_line": ou_s[1] if len(ou_s) > 1 else None,
                "open_under": ou_s[2] if len(ou_s) > 2 else None,
                "live_over": ou_s[3] if len(ou_s) > 3 else None,
                "live_line": ou_s[4] if len(ou_s) > 4 else None,
                "live_under": ou_s[5] if len(ou_s) > 5 else None,
                "run_over": ou_s[6] if len(ou_s) > 6 else None,
                "run_line": ou_s[7] if len(ou_s) > 7 else None,
                "run_under": ou_s[8] if len(ou_s) > 8 else None,
            }
            ou_obj["open_line_cn"] = format_ou_cn(ou_obj["open_line"])
            ou_obj["live_line_cn"] = format_ou_cn(ou_obj["live_line"])

            out[mid] = {
                "ah": ah_obj,
                "eu": {"open": eu_open, "live": eu_live, "run": eu_run},
                "ou": ou_obj,
                "ht_ah": {
                    "open_line": ht_ah[1] if len(ht_ah) > 1 else None,
                    "live_line": ht_ah[4] if len(ht_ah) > 4 else None,
                    "live_home": ht_ah[3] if len(ht_ah) > 3 else None,
                    "live_away": ht_ah[5] if len(ht_ah) > 5 else None,
                },
                "ht_ou": {
                    "open_line": ht_ou[1] if len(ht_ou) > 1 else None,
                    "live_line": ht_ou[4] if len(ht_ou) > 4 else None,
                    "live_over": ht_ou[3] if len(ht_ou) > 3 else None,
                    "live_under": ht_ou[5] if len(ht_ou) > 4 else None,
                },
            }
        return out

    def _fetch_single_goal_xml(
        self,
        key: str,
        cid: int,
        label: str,
        canonical_name: str,
    ) -> Tuple[str, str, str, datetime.datetime, Dict[str, Dict[str, Any]]]:
        res: Dict[str, Dict[str, Any]] = {}
        xml_txt = ""
        fetched_at = self._hkt_now()
        try:
            xml_txt = self.fetcher.fetch_bookmaker_odds_xml(cid)
            fetched_at = self._hkt_now()
            if not xml_txt:
                return key, canonical_name, "", fetched_at, res
            root = ET.fromstring(xml_txt)
            for m_node in root.findall(".//m"):
                if not m_node.text:
                    continue
                d = m_node.text.split(",")
                if len(d) < 17:
                    continue
                mid = d[0].strip()
                ah_closed = d[14].strip() != "0"
                eu_closed = d[15].strip() != "0"
                ou_closed = d[16].strip() != "0"
                is_running = (d[13].strip() == "2") or (len(d) > 17 and d[17].strip() == "3")

                ah_line = None if ah_closed else _safe_float(d[2])
                ah_h = None if ah_closed else _safe_float(d[3])
                ah_a = None if ah_closed else _safe_float(d[4])
                eu_h = None if eu_closed else _safe_float(d[6])
                eu_d = None if eu_closed else _safe_float(d[7])
                eu_a = None if eu_closed else _safe_float(d[8])
                ou_line = None if ou_closed else _safe_float(d[10])
                ou_o = None if ou_closed else _safe_float(d[11])
                ou_u = None if ou_closed else _safe_float(d[12])
                open_ah_line = _safe_float(d[-2]) if len(d) >= 16 and _safe_float(d[-2]) is not None else ah_line
                open_ou_line = _safe_float(d[-1]) if len(d) >= 16 and _safe_float(d[-1]) is not None else ou_line

                res[mid] = {
                    "id": cid,
                    "name": label,
                    "canonical_name": canonical_name,
                    "is_running": is_running,
                    "ah_open_line": open_ah_line,
                    "ah_live_line": ah_line,
                    "ah_live_line_cn": format_handicap_cn(ah_line),
                    "ah_home": ah_h,
                    "ah_away": ah_a,
                    # Prevent cross-stage leakage: only expose eu_live for pre-match consensus when not running in-play
                    "eu_live": [eu_h, eu_d, eu_a] if (eu_h and eu_d and eu_a and not is_running) else None,
                    "eu_inplay": [eu_h, eu_d, eu_a] if (eu_h and eu_d and eu_a and is_running) else None,
                    "ou_open_line": open_ou_line,
                    "ou_live_line": ou_line,
                    "ou_over": ou_o,
                    "ou_under": ou_u,
                }
        except Exception as exc:
            logger.warning("Bookmaker XML fetch/parse error for %s (cid=%d): %s", canonical_name, cid, exc)
        return key, canonical_name, xml_txt, fetched_at, res

    def _fetch_corner_odds(self) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        try:
            txt = self.fetcher.get_text(
                SB_CORNER_ENDPOINT,
                params=self.fetcher.cache_buster(),
                timeout=7.5,
            )
            for m in re.finditer(r'sCornerData\[(\d+)\]="([^"]+)"', txt):
                mid = m.group(1)
                parts = m.group(2).split("^")
                let_p = parts[0].split(",") if len(parts) > 0 else []
                tot_p = parts[1].split(",") if len(parts) > 1 else []
                out[mid] = {
                    "ah_open": [_safe_float(let_p[0]), _safe_float(let_p[1]), _safe_float(let_p[2])] if len(let_p) >= 3 else None,
                    "ah_live": [_safe_float(let_p[3]), _safe_float(let_p[4]), _safe_float(let_p[5])] if len(let_p) >= 6 else None,
                    "ou_open": [_safe_float(tot_p[0]), _safe_float(tot_p[1]), _safe_float(tot_p[2])] if len(tot_p) >= 3 else None,
                    "ou_live": [_safe_float(tot_p[3]), _safe_float(tot_p[4]), _safe_float(tot_p[5])] if len(tot_p) >= 6 else None,
                }
        except Exception as exc:
            logger.warning("Corner odds fetch warning: %s", exc)
        return out

    # ------------------------------------------------------------------
    # 2. FAST PARALLEL HTTP-206 SCANNER FOR HKJC (香港馬會 ID=432) & 1X2 HEADERS
    # ------------------------------------------------------------------
    def _scan_one_1x2_header(self, mid: str) -> Tuple[str, Dict[str, Any]]:
        info: Dict[str, Any] = {"is_hkjc": False, "hkjc": None, "jc_official": None}
        try:
            txt = self._get_text(
                f"https://1x2d.titan007.com/{mid}.js",
                timeout=4.8,
                extra_headers={"Range": "bytes=0-11000"},
                max_retries=1,
            )
            for item in re.findall(r'"(\d+\|\d+\|[^"]+)"', txt):
                f = item.split("|")
                if len(f) < 20:
                    continue
                cid = f[0]
                if cid == "432" or "HK Jockey" in f[2]:
                    open_arr = [_safe_float(f[3]), _safe_float(f[4]), _safe_float(f[5])]
                    live_arr = [_safe_float(f[10]), _safe_float(f[11]), _safe_float(f[12])]
                    if not all(live_arr):
                        live_arr = open_arr
                    info["is_hkjc"] = True
                    info["hkjc"] = {
                        "odds_id": f[1],
                        "name": "香港馬會 HKJC",
                        "open": open_arr,
                        "live": live_arr,
                        "win_prob": [_safe_float(f[13]), _safe_float(f[14]), _safe_float(f[15])],
                        "return_rate": _safe_float(f[16]),
                        "kelly": [_safe_float(f[17]), _safe_float(f[18]), _safe_float(f[19])],
                        "updated_raw": f[20] if len(f) > 20 else "",
                    }
                elif cid == "1129":
                    open_arr = [_safe_float(f[3]), _safe_float(f[4]), _safe_float(f[5])]
                    live_arr = [_safe_float(f[10]), _safe_float(f[11]), _safe_float(f[12])]
                    info["jc_official"] = {"open": open_arr, "live": live_arr}
        except Exception:
            pass
        return mid, info

    def _refresh_hkjc_headers(self, match_ids: List[str], force_hkjc_refresh: bool = False) -> None:
        now = time.time()
        todo = []
        for mid in match_ids:
            cached = self._1x2_header_cache.get(mid)
            if cached is None:
                todo.append(mid)
            elif force_hkjc_refresh and cached[1].get("is_hkjc") and (now - cached[0] > 40):
                todo.append(mid)
            elif now - cached[0] > 300:
                todo.append(mid)

        if not todo:
            return

        rows_to_save = []
        workers = 1 if self.config.polite_delay_enabled else 16
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for mid, res in pool.map(self._scan_one_1x2_header, todo):
                self._1x2_header_cache[mid] = (now, res)
                rows_to_save.append((mid, now, json.dumps(res, ensure_ascii=False)))

        if rows_to_save:
            with self._db_lock:
                conn = sqlite3.connect(self.db_path, timeout=10.0)
                try:
                    conn.executemany(
                        "INSERT OR REPLACE INTO hkjc_header_cache (match_id, fetched_ts, payload_json) VALUES (?, ?, ?)",
                        rows_to_save,
                    )
                    conn.commit()
                finally:
                    conn.close()

    # ------------------------------------------------------------------
    # 3. CONTINUOUS WATER-LEVEL SQLITE TIME-SERIES TRACKER
    # ------------------------------------------------------------------
    def _record_ticks_and_detect_flashes(self, matches_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        now_ms = int(time.time() * 1000)
        time_lbl = self._hkt_now().strftime("%H:%M:%S")
        open_lbl = "初盤"
        flashes: List[Dict[str, Any]] = []
        to_insert: List[Tuple[Any, ...]] = []

        with self._db_lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                cur = conn.execute("SELECT DISTINCT match_id FROM odds_ticks")
                seeded_ids = {r[0] for r in cur.fetchall()}

                for m in matches_list:
                    mid = m["id"]
                    odds = m["odds"]
                    ah = odds["ah"]
                    ou = odds["ou"]
                    eu = odds["eu"]
                    hkjc = m.get("hkjc")

                    is_live_match = m["status"]["group"] == "live"
                    cur_ah_h = ah["run_home"] if (is_live_match and ah["run_home"]) else ah["live_home"]
                    cur_ah_l = ah["run_line"] if (is_live_match and ah["run_line"] is not None) else ah["live_line"]
                    cur_ah_a = ah["run_away"] if (is_live_match and ah["run_away"]) else ah["live_away"]

                    cur_ou_o = ou["run_over"] if (is_live_match and ou["run_over"]) else ou["live_over"]
                    cur_ou_l = ou["run_line"] if (is_live_match and ou["run_line"] is not None) else ou["live_line"]
                    cur_ou_u = ou["run_under"] if (is_live_match and ou["run_under"]) else ou["live_under"]

                    hk_h = hkjc["live"][0] if (hkjc and hkjc.get("live")) else None
                    hk_a = hkjc["live"][2] if (hkjc and hkjc.get("live")) else None

                    if mid not in seeded_ids:
                        # Seed Opening (初盤) + initial Live (即時)
                        if ah["open_home"] is not None:
                            to_insert.append((mid, now_ms - 60000, open_lbl, "ah", "crown", ah["open_home"], ah["open_line"], ah["open_away"], "初盤"))
                        if cur_ah_h is not None and (cur_ah_h != ah["open_home"] or cur_ah_l != ah["open_line"]):
                            stg = "滾球" if (is_live_match and ah["run_home"]) else "即時"
                            to_insert.append((mid, now_ms, time_lbl, "ah", "crown", cur_ah_h, cur_ah_l, cur_ah_a, stg))

                        if ou["open_over"] is not None:
                            to_insert.append((mid, now_ms - 60000, open_lbl, "ou", "crown", ou["open_over"], ou["open_line"], ou["open_under"], "初盤"))
                        if cur_ou_o is not None and (cur_ou_o != ou["open_over"] or cur_ou_l != ou["open_line"]):
                            stg = "滾球" if (is_live_match and ou["run_over"]) else "即時"
                            to_insert.append((mid, now_ms, time_lbl, "ou", "crown", cur_ou_o, cur_ou_l, cur_ou_u, stg))

                        if hkjc and hkjc.get("open") and hkjc["open"][0]:
                            to_insert.append((mid, now_ms - 60000, open_lbl, "eu", "hkjc", hkjc["open"][0], hkjc["open"][1], hkjc["open"][2], "初盤"))
                            if hkjc.get("live") and hkjc["live"] != hkjc["open"]:
                                to_insert.append((mid, now_ms, time_lbl, "eu", "hkjc", hkjc["live"][0], hkjc["live"][1], hkjc["live"][2], "即時"))
                    else:
                        prev = self._prev_waters.get(mid)
                        if prev:
                            p_ah_h, p_ah_l, p_ah_a, p_ou_o, p_ou_l, p_ou_u, p_hk_h, p_hk_a = prev
                            if cur_ah_h is not None and (cur_ah_h != p_ah_h or cur_ah_l != p_ah_l or cur_ah_a != p_ah_a):
                                stg = "滾球" if is_live_match else "即時"
                                to_insert.append((mid, now_ms, time_lbl, "ah", "crown", cur_ah_h, cur_ah_l, cur_ah_a, stg))
                                if p_ah_h is not None and cur_ah_h != p_ah_h:
                                    direction = "down" if cur_ah_h < p_ah_h else "up"
                                    flashes.append({
                                        "match_id": mid,
                                        "time": time_lbl,
                                        "match": f"{m['home_hk']} vs {m['away_hk']}",
                                        "league": m["league_hk"],
                                        "market": "亞盤主水",
                                        "old": p_ah_h,
                                        "new": cur_ah_h,
                                        "dir": direction,
                                    })
                            if cur_ou_o is not None and (cur_ou_o != p_ou_o or cur_ou_l != p_ou_l or cur_ou_u != p_ou_u):
                                stg = "滾球" if is_live_match else "即時"
                                to_insert.append((mid, now_ms, time_lbl, "ou", "crown", cur_ou_o, cur_ou_l, cur_ou_u, stg))
                                if p_ou_o is not None and cur_ou_o != p_ou_o:
                                    direction = "down" if cur_ou_o < p_ou_o else "up"
                                    flashes.append({
                                        "match_id": mid,
                                        "time": time_lbl,
                                        "match": f"{m['home_hk']} vs {m['away_hk']}",
                                        "league": m["league_hk"],
                                        "market": "大球水位",
                                        "old": p_ou_o,
                                        "new": cur_ou_o,
                                        "dir": direction,
                                    })
                            if hk_h is not None and p_hk_h is not None and (hk_h != p_hk_h or hk_a != p_hk_a):
                                to_insert.append((mid, now_ms, time_lbl, "eu", "hkjc", hkjc["live"][0], hkjc["live"][1], hkjc["live"][2], "即時"))
                                flashes.append({
                                    "match_id": mid,
                                    "time": time_lbl,
                                    "match": f"{m['home_hk']} vs {m['away_hk']}",
                                    "league": m["league_hk"],
                                    "market": "馬會主勝",
                                    "old": p_hk_h,
                                    "new": hk_h,
                                    "dir": "down" if hk_h < p_hk_h else "up",
                                })

                    self._prev_waters[mid] = (cur_ah_h, cur_ah_l, cur_ah_a, cur_ou_o, cur_ou_l, cur_ou_u, hk_h, hk_a)

                    # Attach quick water-drift metadata directly onto match card for UI arrows
                    m["water_trend"] = {
                        "ah_home_dir": (
                            "down"
                            if (ah["open_home"] and cur_ah_h and cur_ah_h < ah["open_home"] - 0.005)
                            else ("up" if (ah["open_home"] and cur_ah_h and cur_ah_h > ah["open_home"] + 0.005) else "flat")
                        ),
                        "ah_away_dir": (
                            "down"
                            if (ah["open_away"] and cur_ah_a and cur_ah_a < ah["open_away"] - 0.005)
                            else ("up" if (ah["open_away"] and cur_ah_a and cur_ah_a > ah["open_away"] + 0.005) else "flat")
                        ),
                        "ah_line_changed": (
                            ah["open_line"] is not None
                            and cur_ah_l is not None
                            and abs(float(cur_ah_l) - float(ah["open_line"])) >= 0.25
                        ),
                        "ou_over_dir": (
                            "down"
                            if (ou["open_over"] and cur_ou_o and cur_ou_o < ou["open_over"] - 0.005)
                            else ("up" if (ou["open_over"] and cur_ou_o and cur_ou_o > ou["open_over"] + 0.005) else "flat")
                        ),
                    }

                if to_insert:
                    conn.executemany(
                        """
                        INSERT INTO odds_ticks (match_id, epoch_ms, time_label, market, bookmaker, v1, line, v2, stage)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        to_insert,
                    )
                    conn.commit()
            finally:
                conn.close()

        return flashes

    def _classify_hkjc_subtags(self, m: Dict[str, Any]) -> List[str]:
        if not m.get("is_hkjc"):
            return []
        tags = ["all"]
        lg = m.get("league_hk", "")
        if any(k in lg for k in FOCUS_LEAGUE_KEYWORDS):
            tags.append("focus")
        pred = m.get("prediction") or {}
        if pred.get("confidence", 0) >= 70:
            tags.append("elite")
        wt = m.get("water_trend") or {}
        if pred.get("is_sharp_move") or wt.get("ah_line_changed") or wt.get("ah_home_dir") != "flat":
            tags.append("sharp")
        if pred.get("ou_prob", 50) >= 57.5 or pred.get("xg_total", 2.5) >= 2.85 or pred.get("xg_total", 2.5) <= 2.15:
            tags.append("goals")
        st_grp = m["status"]["group"]
        ko_ep = m["status"].get("kickoff_epoch") or 0
        now_ep = int(time.time())
        if st_grp == "live" or (st_grp == "upcoming" and 0 < (ko_ep - now_ep) <= 4 * 3600):
            tags.append("live_soon")
        return tags

    def sync_all_matches(
        self,
        force_hkjc_refresh: bool = False,
        skip_hkjc_scan: bool = False,
    ) -> Dict[str, Any]:
        """
        Full live poll across Titan007 match feed, Asian Handicap/O-U waters, 10 bookmakers & HKJC,
        persisting normalized `matches` and anti-leakage `odds_snapshots` into SQLite.
        """
        workers = 1 if self.config.polite_delay_enabled else 10
        active_book_items = [
            (k, cid, lbl, canon)
            for k, (cid, lbl, canon) in BOOKMAKER_XML_MAP.items()
            if cid in self.config.bookmaker_ids
        ]

        if workers == 1:
            date_label, raw_matches, norm_records = self._fetch_bfdata()
            sb_map = self._fetch_sb_odds()
            corner_map = self._fetch_corner_odds()
            book_results = [
                self._fetch_single_goal_xml(k, cid, lbl, canon)
                for k, cid, lbl, canon in active_book_items
            ]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                f_bf = pool.submit(self._fetch_bfdata)
                f_sb = pool.submit(self._fetch_sb_odds)
                f_cn = pool.submit(self._fetch_corner_odds)
                f_books = [
                    pool.submit(self._fetch_single_goal_xml, k, cid, lbl, canon)
                    for k, cid, lbl, canon in active_book_items
                ]

                date_label, raw_matches, norm_records = f_bf.result()
                sb_map = f_sb.result()
                corner_map = f_cn.result()
                book_results = [fb.result() for fb in f_books]

        book_maps = {k: res for k, _canon, _xml, _ts, res in book_results}

        # 1) Persist normalized matches to SQLite (`FT` settled matches are never overwritten)
        match_stats = self.storage.upsert_matches(norm_records)
        matches_by_id = {r.match_id: r for r in norm_records}
        with self._state_lock:
            self._match_records = matches_by_id

        # 2) Scan / refresh HKJC (ID=432) coverage across matches unless skipped in quick CLI mode
        all_ids = [m["id"] for m in raw_matches]
        if not skip_hkjc_scan:
            self._refresh_hkjc_headers(all_ids, force_hkjc_refresh=force_hkjc_refresh)

        # 3) Parse & persist multi-bookmaker + HKJC anti-leakage `odds_snapshots`
        all_snapshots: List[OddsSnapshot] = []
        for _k, canon_name, xml_txt, fetched_at, _res in book_results:
            if xml_txt:
                all_snapshots.extend(
                    parse_goal_xml_odds(
                        xml_payload=xml_txt,
                        bookmaker=canon_name,
                        matches_by_id=matches_by_id,
                        recorded_at=fetched_at,
                        include_inplay=self.config.include_inplay_odds,
                    )
                )

        now_hk = self._hkt_now()
        for mid, m_rec in matches_by_id.items():
            hdr_info = self._1x2_header_cache.get(mid, (0, {}))[1]
            hkjc_snap = build_hkjc_snapshot(m_rec, hdr_info.get("hkjc"), now_hk)
            if hkjc_snap is not None:
                all_snapshots.append(hkjc_snap)

        odds_stats = self.storage.insert_odds_snapshots(
            all_snapshots,
            min_interval_seconds=self.config.min_snapshot_interval_seconds,
        )
        self.last_db_write_summary = {
            "matches_inserted": match_stats.inserted,
            "matches_updated": match_stats.updated,
            "matches_skipped_settled": match_stats.skipped_settled,
            "matches_skipped_unchanged": match_stats.skipped_unchanged,
            "snapshots_parsed": len(all_snapshots),
            "snapshots_inserted": odds_stats.total_inserted,
            "snapshots_changed": odds_stats.inserted_changed,
            "snapshots_interval": odds_stats.inserted_interval,
            "snapshots_skipped_dup": odds_stats.skipped_duplicate,
            "snapshots_skipped_leakage": odds_stats.skipped_leakage_guard,
        }
        logger.info("SQLite sync summary: %s", self.last_db_write_summary)

        enriched: List[Dict[str, Any]] = []
        for m in raw_matches:
            mid = m["id"]
            sb = sb_map.get(mid)

            # Fallback to Crown / Bet365 XML if sbOddsData didn't list this match
            crown_bk = book_maps.get("crown", {}).get(mid)
            b365_bk = book_maps.get("bet365", {}).get(mid)
            fb_bk = crown_bk or b365_bk

            if sb:
                odds_obj = sb
            else:
                ah_l = fb_bk["ah_live_line"] if fb_bk else m.get("bf_ah_hint")
                ou_l = fb_bk["ou_live_line"] if fb_bk else m.get("bf_ou_hint")
                odds_obj = {
                    "ah": {
                        "open_home": fb_bk["ah_home"] if fb_bk else None,
                        "open_line": fb_bk["ah_open_line"] if fb_bk else ah_l,
                        "open_away": fb_bk["ah_away"] if fb_bk else None,
                        "live_home": fb_bk["ah_home"] if fb_bk else None,
                        "live_line": ah_l,
                        "live_away": fb_bk["ah_away"] if fb_bk else None,
                        "run_home": None,
                        "run_line": None,
                        "run_away": None,
                        "open_line_cn": format_handicap_cn(fb_bk["ah_open_line"] if fb_bk else ah_l),
                        "live_line_cn": format_handicap_cn(ah_l),
                        "run_line_cn": "未開盤",
                    },
                    "eu": {
                        "open": fb_bk["eu_live"] if fb_bk else None,
                        "live": fb_bk["eu_live"] if fb_bk else None,
                        "run": fb_bk.get("eu_inplay") if fb_bk else None,
                    },
                    "ou": {
                        "open_over": fb_bk["ou_over"] if fb_bk else None,
                        "open_line": fb_bk["ou_open_line"] if fb_bk else ou_l,
                        "open_under": fb_bk["ou_under"] if fb_bk else None,
                        "live_over": fb_bk["ou_over"] if fb_bk else None,
                        "live_line": ou_l,
                        "live_under": fb_bk["ou_under"] if fb_bk else None,
                        "run_over": None,
                        "run_line": None,
                        "run_under": None,
                        "open_line_cn": format_ou_cn(fb_bk["ou_open_line"] if fb_bk else ou_l),
                        "live_line_cn": format_ou_cn(ou_l),
                    },
                    "ht_ah": {},
                    "ht_ou": {},
                }

            m["odds"] = odds_obj
            m["corners_odds"] = corner_map.get(mid)

            per_match_books = {}
            for bk_key in BOOKMAKER_XML_MAP:
                if mid in book_maps.get(bk_key, {}):
                    per_match_books[bk_key] = book_maps[bk_key][mid]
            m["bookmakers"] = per_match_books

            hdr = self._1x2_header_cache.get(mid, (0, {}))[1]
            m["is_hkjc"] = bool(hdr.get("is_hkjc"))
            m["hkjc"] = hdr.get("hkjc")
            m["jc_official"] = hdr.get("jc_official")

            # Use cached deep detail if already fetched to enrich prediction even on list view
            cached_det = self._detail_cache.get(mid)
            m["prediction"] = compute_prediction(m, cached_det[1] if cached_det else None)
            enriched.append(m)

        flashes = self._record_ticks_and_detect_flashes(enriched)

        # Assign HKJC sub-classifications after water_trend & prediction are ready
        hkjc_idx = 1
        for m in enriched:
            if m["is_hkjc"]:
                m["hkjc_code"] = f"FB{1000 + hkjc_idx:04d}"
                hkjc_idx += 1
            else:
                m["hkjc_code"] = ""
            m["hkjc_tags"] = self._classify_hkjc_subtags(m)

        now_hk = self._hkt_now()
        with self._state_lock:
            self.matches = {m["id"]: m for m in enriched}
            self.match_order = [m["id"] for m in enriched]
            self.match_date_label = date_label
            self.last_sync_epoch = time.time()
            self.last_sync_iso = now_hk.strftime("%Y-%m-%d %H:%M:%S HKT")
            self.sync_count += 1
            if flashes:
                self.recent_changes = (flashes + self.recent_changes)[:35]

        payload = self.get_overview_payload()
        self._broadcast_sse({"type": "sync", "updated_at": self.last_sync_iso, "flashes": flashes, "sync_count": self.sync_count})
        return payload

    def backfill_archive_dates(self, archive_dates: List[str]) -> Dict[str, int]:
        """Backfill historical finished matches (`Over_YYYYMMDD.htm`) into SQLite `matches`."""
        total_parsed = 0
        total_inserted = 0
        total_skipped_settled = 0
        for yyyymmdd in archive_dates:
            try:
                html_txt = self.fetcher.fetch_archive_html(yyyymmdd, kind="over")
                records = parse_archive_html_matches(html_txt, yyyymmdd)
                st = self.storage.upsert_matches(records)
                total_parsed += len(records)
                total_inserted += st.inserted
                total_skipped_settled += st.skipped_settled
                logger.info(
                    "Archive %s backfilled: parsed=%d, inserted=%d, skipped_settled=%d",
                    yyyymmdd,
                    len(records),
                    st.inserted,
                    st.skipped_settled,
                )
            except Exception as exc:
                logger.error("Failed archive backfill for %s: %s", yyyymmdd, exc)
        return {
            "parsed": total_parsed,
            "inserted": total_inserted,
            "skipped_settled": total_skipped_settled,
        }

    def get_overview_payload(self) -> Dict[str, Any]:
        db_summary = self.storage.get_db_summary()
        with self._state_lock:
            items = [self.matches[mid] for mid in self.match_order if mid in self.matches]
            hkjc_items = [m for m in items if m.get("is_hkjc")]
            live_cnt = sum(1 for m in items if m["status"]["group"] == "live")
            upcoming_cnt = sum(1 for m in items if m["status"]["group"] == "upcoming")
            leagues_map: Dict[str, Dict[str, Any]] = {}
            for m in items:
                lg = m["league_hk"]
                lg_cn = m.get("league_cn") or lg
                if lg not in leagues_map:
                    leagues_map[lg] = {
                        "name": lg,
                        "name_cn": lg_cn,
                        "color": m["league_color"],
                        "count": 0,
                        "hkjc_count": 0,
                    }
                leagues_map[lg]["count"] += 1
                if m.get("is_hkjc"):
                    leagues_map[lg]["hkjc_count"] += 1

            return {
                "date_label": self.match_date_label,
                "updated_at": self.last_sync_iso,
                "sync_count": self.sync_count,
                "poll_interval_sec": 8,
                "db_stats": db_summary,
                "counts": {
                    "total_outer": len(items),
                    "hkjc_total": len(hkjc_items),
                    "live": live_cnt,
                    "upcoming": upcoming_cnt,
                    "hkjc_focus": sum(1 for m in hkjc_items if "focus" in m.get("hkjc_tags", [])),
                    "hkjc_elite": sum(1 for m in hkjc_items if "elite" in m.get("hkjc_tags", [])),
                    "hkjc_sharp": sum(1 for m in hkjc_items if "sharp" in m.get("hkjc_tags", [])),
                    "hkjc_goals": sum(1 for m in hkjc_items if "goals" in m.get("hkjc_tags", [])),
                    "hkjc_live_soon": sum(1 for m in hkjc_items if "live_soon" in m.get("hkjc_tags", [])),
                },
                "leagues": sorted(leagues_map.values(), key=lambda x: (-x["hkjc_count"], -x["count"])),
                "recent_changes": self.recent_changes[:20],
                "matches": items,
            }

    # ------------------------------------------------------------------
    # 4. DEEP PER-MATCH SCRAPER (1x2d full tick history + panlu H2H/recent + detail Lineup/Injuries/Tech)
    # ------------------------------------------------------------------
    def _fetch_1x2_full_history(self, mid: str) -> Dict[str, Any]:
        result: Dict[str, Any] = {"bookmakers": [], "histories": {}}
        priority_cids = {
            "432": ("hkjc", "香港馬會 HKJC", 0),
            "80": ("macauslot", "澳彩 Macauslot", 1),
            "281": ("bet365", "Bet365", 2),
            "545": ("crown_eu", "皇冠 Crown", 3),
            "177": ("pinnacle", "平博 Pinnacle", 4),
            "115": ("williamhill", "威廉希爾 William Hill", 5),
            "82": ("ladbrokes", "立博 Ladbrokes", 6),
            "90": ("easybets", "易勝博 Easybets", 7),
            "81": ("vcbet", "韋德 VCbet", 8),
            "16": ("10bet", "10BET", 9),
            "104": ("interwetten", "Interwetten", 10),
            "474": ("sbobet_eu", "利記 SBOBET", 11),
            "1129": ("jingcai", "競彩官方", 12),
        }
        try:
            txt = self._get_text(f"https://1x2d.titan007.com/{mid}.js", timeout=8.5)

            odds_id_to_key: Dict[str, str] = {}
            parsed_books: List[Tuple[int, Dict[str, Any]]] = []
            seen_keys = set()

            for item in re.findall(r'"(\d+\|\d+\|[^"]+)"', txt):
                f = item.split("|")
                if len(f) < 20:
                    continue
                cid = f[0]
                oid = f[1]
                en_name = f[2].strip()
                cn_name = f[21].strip() if len(f) > 21 else ""

                if cid in priority_cids:
                    bkey, blabel, prio = priority_cids[cid]
                elif "HK Jockey" in en_name:
                    bkey, blabel, prio = "hkjc", "香港馬會 HKJC", 0
                else:
                    bkey = f"bk_{cid}"
                    clean_cn = cn_name.replace("*", "").split("(")[0].strip()
                    blabel = f"{en_name}" if en_name else (clean_cn or f"外圍 #{cid}")
                    prio = 50

                if bkey in seen_keys:
                    continue
                seen_keys.add(bkey)
                odds_id_to_key[oid] = bkey

                parsed_books.append(
                    (
                        prio,
                        {
                            "key": bkey,
                            "cid": cid,
                            "odds_id": oid,
                            "name": blabel,
                            "open": [_safe_float(f[3]), _safe_float(f[4]), _safe_float(f[5])],
                            "live": [
                                _safe_float(f[10]) or _safe_float(f[3]),
                                _safe_float(f[11]) or _safe_float(f[4]),
                                _safe_float(f[12]) or _safe_float(f[5]),
                            ],
                            "probs": [_safe_float(f[13]), _safe_float(f[14]), _safe_float(f[15])],
                            "return_rate": _safe_float(f[16]),
                            "kelly": [_safe_float(f[17]), _safe_float(f[18]), _safe_float(f[19])],
                        },
                    )
                )

            m_det = re.search(r"var\s+gameDetail\s*=\s*Array\((.*?)\);\s*(?:var|$)", txt, re.S)
            if m_det:
                for chunk in re.findall(r'"(\d+\^[^"]+)"', m_det.group(1)):
                    oid, body = chunk.split("^", 1)
                    bkey = odds_id_to_key.get(oid)
                    if not bkey:
                        continue
                    ticks = []
                    entries = [e for e in body.split(";") if e.strip()]
                    for idx, e in enumerate(reversed(entries)):
                        ef = e.split("|")
                        if len(ef) >= 4:
                            h, d, a = _safe_float(ef[0]), _safe_float(ef[1]), _safe_float(ef[2])
                            if h and d and a:
                                ticks.append(
                                    {
                                        "seq": idx + 1,
                                        "time": ef[3].strip(),
                                        "home": h,
                                        "draw": d,
                                        "away": a,
                                        "stage": "初盤" if idx == 0 else ("即時" if idx == len(entries) - 1 else "變水"),
                                    }
                                )
                    if ticks:
                        result["histories"][bkey] = ticks

            parsed_books.sort(key=lambda pair: (pair[0], -len(result["histories"].get(pair[1]["key"], []))))
            result["bookmakers"] = [b for _, b in parsed_books]
        except Exception as exc:
            logger.warning("1x2 history fetch warning for %s: %s", mid, exc)
        return result

    def _fetch_panlu(self, mid: str, home_hk: str, away_hk: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "h2h": [],
            "home_recent": [],
            "away_recent": [],
            "home_summary": {},
            "away_summary": {},
        }
        try:
            txt = self._get_text(
                f"https://bf.titan007.com/panlu/{mid}cn.htm",
                timeout=7.5,
                force_encoding="gb18030",
            )

            m_ids = re.search(r"var\s+hometeamid\s*=\s*(\d+)\s*,\s*guestteamid\s*=\s*(\d+)", txt)
            h_tid = int(m_ids.group(1)) if m_ids else -1
            g_tid = int(m_ids.group(2)) if m_ids else -2

            rows = []
            for m in re.finditer(r"a\[\d+\]\s*=\s*\[(.*?)\];", txt):
                body = m.group(1)
                tokens = [t.strip().strip("'\"") for t in re.split(r",(?=(?:[^']*'[^']*')*[^']*$)", body)]
                if len(tokens) < 13:
                    continue
                r_htid = _safe_int(tokens[6], 0)
                r_gtid = _safe_int(tokens[7], 0)
                hs = _safe_int(tokens[8], 0)
                gs = _safe_int(tokens[9], 0)
                hhs = _safe_int(tokens[10], 0)
                ghs = _safe_int(tokens[11], 0)
                line = _safe_float(tokens[12])
                ou_flag = _safe_float(tokens[15]) if len(tokens) > 15 else None

                r_home_name = home_hk if r_htid == h_tid else (away_hk if r_htid == g_tid else self.to_hk(tokens[4]))
                r_away_name = home_hk if r_gtid == h_tid else (away_hk if r_gtid == g_tid else self.to_hk(tokens[5]))

                rows.append(
                    {
                        "match_id": tokens[0],
                        "league": self.to_hk(tokens[1]),
                        "color": tokens[2],
                        "date": tokens[3],
                        "home": r_home_name,
                        "away": r_away_name,
                        "home_tid": r_htid,
                        "away_tid": r_gtid,
                        "score": f"{hs}-{gs}",
                        "ht_score": f"{hhs}-{ghs}",
                        "hs": hs,
                        "gs": gs,
                        "line": line,
                        "line_cn": format_handicap_cn(line) if line is not None else "—",
                        "total_goals": hs + gs,
                        "ou_ref": ou_flag,
                    }
                )

            def summarize_for_team(team_id: int, subset: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
                enriched_rows = []
                wins = draws = losses = cover_w = cover_p = cover_l = over_cnt = 0
                gf = ga = 0
                for r in subset[:10]:
                    is_home = r["home_tid"] == team_id
                    my_g = r["hs"] if is_home else r["gs"]
                    op_g = r["gs"] if is_home else r["hs"]
                    gf += my_g
                    ga += op_g
                    if my_g > op_g:
                        wdl = "勝"
                        wins += 1
                    elif my_g == op_g:
                        wdl = "和"
                        draws += 1
                    else:
                        wdl = "負"
                        losses += 1

                    pan_res = "—"
                    if r["line"] is not None:
                        net = (r["hs"] - r["gs"]) - float(r["line"])
                        if not is_home:
                            net = -net
                        if net > 0.05:
                            pan_res = "贏"
                            cover_w += 1
                        elif abs(net) <= 0.05:
                            pan_res = "走"
                            cover_p += 1
                        else:
                            pan_res = "輸"
                            cover_l += 1

                    ref_ou = r["ou_ref"] if (r["ou_ref"] and r["ou_ref"] >= 1.5) else 2.5
                    is_over = r["total_goals"] > ref_ou
                    if is_over:
                        over_cnt += 1
                    ou_res = "大" if is_over else ("走" if abs(r["total_goals"] - ref_ou) < 1e-4 else "細")

                    rc = dict(r)
                    rc["wdl"] = wdl
                    rc["pan_res"] = pan_res
                    rc["ou_res"] = ou_res
                    enriched_rows.append(rc)

                cnt = len(enriched_rows)
                pan_tot = cover_w + cover_l
                summary = {
                    "count": cnt,
                    "wins": wins,
                    "draws": draws,
                    "losses": losses,
                    "win_rate": round(wins * 100 / cnt) if cnt else 0,
                    "cover_rate": round(cover_w * 100 / pan_tot) if pan_tot else 50,
                    "over_rate": round(over_cnt * 100 / cnt) if cnt else 50,
                    "avg_gf": round(gf / cnt, 2) if cnt else 0.0,
                    "avg_ga": round(ga / cnt, 2) if cnt else 0.0,
                }
                return enriched_rows, summary

            h2h_raw = [r for r in rows if {r["home_tid"], r["away_tid"]} == {h_tid, g_tid}]
            home_raw = [r for r in rows if (r["home_tid"] == h_tid or r["away_tid"] == h_tid) and r not in h2h_raw]
            away_raw = [r for r in rows if (r["home_tid"] == g_tid or r["away_tid"] == g_tid) and r not in h2h_raw]

            if len(home_raw) < 10:
                home_raw = [r for r in rows if (r["home_tid"] == h_tid or r["away_tid"] == h_tid)]
            if len(away_raw) < 10:
                away_raw = [r for r in rows if (r["home_tid"] == g_tid or r["away_tid"] == g_tid)]

            out["h2h"], out["h2h_summary"] = summarize_for_team(h_tid, h2h_raw)
            out["home_recent"], out["home_summary"] = summarize_for_team(h_tid, home_raw)
            out["away_recent"], out["away_summary"] = summarize_for_team(g_tid, away_raw)
        except Exception as exc:
            logger.warning("Panlu fetch warning for %s: %s", mid, exc)
        return out

    def _fetch_detail_lineup_and_tech(self, mid: str) -> Dict[str, Any]:
        lineup_data: Dict[str, Any] = {
            "title": "預計陣容",
            "home_formation": "",
            "away_formation": "",
            "home_coach": "",
            "away_coach": "",
            "home_rows": [],
            "away_rows": [],
            "home_subs": [],
            "away_subs": [],
            "home_value_wan_eur": 0,
            "away_value_wan_eur": 0,
        }
        injuries_data: Dict[str, List[Dict[str, str]]] = {"home": [], "away": []}
        tech_data: Dict[str, Any] = {"rows": []}

        try:
            txt = self._get_text(f"https://live.titan007.com/detail/{mid}cn.htm", timeout=8.0)

            # 1. Formations & Coaches
            m_hn = re.search(r'<div class="homeN">(.*?)</div>', txt, re.S)
            if m_hn:
                hn_txt = re.sub(r"<[^>]+>", " ", m_hn.group(1))
                fm = re.search(r"(\d(?:-\d){2,4})", hn_txt)
                if fm:
                    lineup_data["home_formation"] = fm.group(1)
                cm = re.search(r"主教练[:：]\s*([^)）<]+)", m_hn.group(1))
                if cm:
                    lineup_data["home_coach"] = self.to_hk(cm.group(1))

            m_gn = re.search(r'<div class="guestN">(.*?)</div>', txt, re.S)
            if m_gn:
                gn_txt = re.sub(r"<[^>]+>", " ", m_gn.group(1))
                fm = re.search(r"(\d(?:-\d){2,4})", gn_txt)
                if fm:
                    lineup_data["away_formation"] = fm.group(1)
                cm = re.search(r"主教练[:：]\s*([^)）<]+)", m_gn.group(1))
                if cm:
                    lineup_data["away_coach"] = self.to_hk(cm.group(1))

            if "首发阵容" in txt:
                lineup_data["title"] = "官方首發陣容"

            def parse_pitch_side(side_html: str) -> Tuple[List[List[Dict[str, Any]]], int]:
                pitch_rows: List[List[Dict[str, Any]]] = []
                total_val = 0
                boxes = re.split(r"<div class=['\"]playBox['\"][^>]*>", side_html)[1:]
                for box in boxes:
                    row_players = []
                    play_chunks = re.split(r"<div class=['\"]play['\"]", box)[1:]
                    for pc in play_chunks:
                        num_m = re.search(r'<em class="num">\s*(\d+)\s*</em>', pc)
                        name_m = re.search(r"<div class=['\"]name['\"]>\s*<a[^>]*>([^<]+)</a>", pc)
                        if not name_m:
                            continue
                        full_m = re.search(r"姓名：([^<]+)</li>", pc)
                        bday_m = re.search(r"生日：([^<]+)</li>", pc)
                        ht_m = re.search(r"身高：(\d+)", pc)
                        val_m = re.search(r"身价：(\d+)", pc)
                        nat_m = re.search(r"国籍：([^<]+)</li>", pc)
                        val_num = int(val_m.group(1)) if val_m else 0
                        total_val += val_num
                        row_players.append(
                            {
                                "number": num_m.group(1) if num_m else "",
                                "name": self.to_hk(name_m.group(1)),
                                "full_name": self.to_hk(full_m.group(1)) if full_m else self.to_hk(name_m.group(1)),
                                "birthday": bday_m.group(1).strip() if bday_m else "",
                                "height_cm": int(ht_m.group(1)) if ht_m else None,
                                "value_wan_eur": val_num,
                                "nationality": self.to_hk(nat_m.group(1)) if nat_m else "",
                                "is_captain": ('class="captain"' in pc or "class='captain'" in pc),
                            }
                        )
                    if row_players:
                        pitch_rows.append(row_players)
                return pitch_rows, total_val

            mb2_idx = txt.find('id="matchBox2"')
            if mb2_idx != -1:
                sub_idx = txt.find('<div class="backupPlay', mb2_idx)
                end_pitch = sub_idx if sub_idx != -1 else txt.find('id="icons"', mb2_idx)
                mb2 = txt[mb2_idx : (end_pitch if end_pitch != -1 else mb2_idx + 20000)]
                h_start = mb2.find('<div class="home">')
                g_split = mb2.find('<div class="guest">')
                if h_start != -1 and g_split != -1:
                    h_rows, h_val = parse_pitch_side(mb2[h_start:g_split])
                    # Away pitch rows run from goalkeeper/forwards; reverse row order so GK is at bottom/end cleanly
                    a_rows, a_val = parse_pitch_side(mb2[g_split:])
                    lineup_data["home_rows"] = h_rows
                    lineup_data["away_rows"] = a_rows
                    lineup_data["home_value_wan_eur"] = h_val
                    lineup_data["away_value_wan_eur"] = a_val

            # 2. Substitutes & Injuries (backupPlay blocks split by bu_txt)
            def parse_backup_list(chunk: str) -> List[Dict[str, str]]:
                items = []
                for pm in re.finditer(
                    r"<div class=['\"]name['\"]>\s*<i>(\d*)</i>\s*<a[^>]*>([^<]+)</a>\s*</div>(?:\s*<div class=['\"]eventicon['\"]>([^<]*)</div>)?",
                    chunk,
                    re.S,
                ):
                    items.append(
                        {
                            "number": pm.group(1).strip(),
                            "name": self.to_hk(pm.group(2)),
                            "reason": self.to_hk(pm.group(3) or ""),
                        }
                    )
                return items

            icons_idx = txt.find('id="icons"')
            bp_region = txt[(mb2_idx if mb2_idx != -1 else 0) : (icons_idx if icons_idx != -1 else len(txt))]
            for bp_chunk in bp_region.split('<div class="backupPlay')[1:]:
                bu_pos = bp_chunk.find('<div class="bu_txt">')
                g_pos = bp_chunk.find('<div class="guest">', bu_pos if bu_pos != -1 else 0)
                if bu_pos == -1 or g_pos == -1:
                    continue
                header_and_home = bp_chunk[:bu_pos]
                center_txt = bp_chunk[bu_pos:g_pos]
                guest_part = bp_chunk[g_pos:]
                if "hurtPlay" in header_and_home[:80] or "伤停" in center_txt:
                    injuries_data["home"] = parse_backup_list(header_and_home)
                    injuries_data["away"] = parse_backup_list(guest_part)
                elif "替补" in center_txt:
                    lineup_data["home_subs"] = parse_backup_list(header_and_home)
                    lineup_data["away_subs"] = parse_backup_list(guest_part)

            # 3. Technical Stats Table (techCountAll: 近3場 / 近10場)
            m_tech = re.search(r'<table id="techCountAll"[^>]*>(.*?)</table>', txt, re.S)
            if m_tech:
                for tr in re.findall(r"<tr>(.*?)</tr>", m_tech.group(1), re.S):
                    tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
                    if len(tds) == 5:
                        vals = [re.sub(r"<[^>]+>", "", td).strip() for td in tds]
                        lbl = self.to_hk(vals[2])
                        h3, h10, a3, a10 = _safe_float(vals[0]), _safe_float(vals[1]), _safe_float(vals[3]), _safe_float(vals[4])
                        if lbl and (h10 is not None or a10 is not None):
                            tech_data["rows"].append(
                                {
                                    "label": lbl,
                                    "home_3": h3,
                                    "home_10": h10,
                                    "away_3": a3,
                                    "away_10": a10,
                                }
                            )
        except Exception:
            pass

        return {"lineup": lineup_data, "injuries": injuries_data, "tech_stats": tech_data}

    def _get_sqlite_ticks(self, mid: str) -> Dict[str, List[Dict[str, Any]]]:
        series: Dict[str, List[Dict[str, Any]]] = {"ah": [], "ou": [], "hkjc": []}
        with self._db_lock:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            try:
                cur = conn.execute(
                    """
                    SELECT time_label, market, bookmaker, v1, line, v2, stage
                    FROM odds_ticks
                    WHERE match_id = ?
                    ORDER BY epoch_ms ASC, id ASC
                    """,
                    (mid,),
                )
                for t_lbl, mkt, bk, v1, ln, v2, stg in cur.fetchall():
                    pt = {"time": t_lbl, "v1": v1, "line": ln, "v2": v2, "stage": stg}
                    if mkt == "ah":
                        series["ah"].append(pt)
                    elif mkt == "ou":
                        series["ou"].append(pt)
                    elif mkt == "eu" and bk == "hkjc":
                        series["hkjc"].append(pt)
            finally:
                conn.close()
        return series

    def get_match_detail(self, mid: str, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            base_match = self.matches.get(mid)
        if not base_match:
            return None

        now = time.time()
        cached = self._detail_cache.get(mid)
        if cached and not force_refresh and (now - cached[0] < 45):
            det = dict(cached[1])
        else:
            workers = 1 if self.config.polite_delay_enabled else 3
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                f_1x2 = pool.submit(self._fetch_1x2_full_history, mid)
                f_pl = pool.submit(self._fetch_panlu, mid, base_match["home_hk"], base_match["away_hk"])
                f_dt = pool.submit(self._fetch_detail_lineup_and_tech, mid)

                eu_hist = f_1x2.result()
                panlu = f_pl.result()
                dt_pack = f_dt.result()

            det = {
                "eu_detail": eu_hist,
                "panlu": panlu,
                "lineup": dt_pack["lineup"],
                "injuries": dt_pack["injuries"],
                "tech_stats": dt_pack["tech_stats"],
                "fetched_at": self._hkt_now().strftime("%H:%M:%S"),
            }
            self._detail_cache[mid] = (now, det)

        # Always attach fresh real-time SQLite water ticks + structured anti-leakage odds_snapshots + 6-factor prediction
        det["recorded_ticks"] = self._get_sqlite_ticks(mid)
        det["sqlite_snapshots"] = self.storage.get_match_snapshots(mid, limit=90)
        enriched_pred = compute_prediction(base_match, det)
        with self._state_lock:
            if mid in self.matches:
                self.matches[mid]["prediction"] = enriched_pred
        det["match"] = base_match
        det["prediction"] = enriched_pred
        return det

    # ------------------------------------------------------------------
    # 5. XINQIU SPORTS (新球體育) FULL ODDS & PER-COMPANY 詳細變化 SCRAPER
    # ------------------------------------------------------------------
    XINQIU_COMPANY_NAMES = {
        48: "香港馬會 HKJC",
        1: "澳彩 Macauslot",
        3: "皇冠 Crown",
        8: "Bet365",
        12: "易勝博 Easybet",
        14: "韋德 VCbet",
        17: "明陞 Mansion88",
        24: "12BET",
        31: "利記 SBOBET",
        35: "盈禾 Yinghe",
        42: "18Bet",
        47: "平博 Pinnacle",
        9: "威廉希爾 WillHill",
        19: "Interwetten",
        50: "1xBet",
        22: "10BET",
    }

    @staticmethod
    def _fmt_xinqiu_time(ts_str: Any) -> str:
        try:
            ts = int(float(ts_str))
            dt = datetime.datetime.fromtimestamp(ts, tz=HK_TZ)
            return dt.strftime("%m-%d %H:%M")
        except Exception:
            return str(ts_str or "")

    def fetch_xinqiu_detail(self, mid: str, oddskind: int, oddsid: str, is_half: int = 0) -> List[Dict[str, Any]]:
        """Fetch complete 早/即/滾 tick-by-tick 詳細變化 for a specific Xinqiu oddsId."""
        url = (
            f"https://m.titan007.com/HandicapDataInterface.ashx"
            f"?scheid={mid}&type=2&oddskind={oddskind}&oddsid={oddsid}&isHalf={is_half}"
        )
        hdrs = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
            "Referer": f"https://m.titan007.com/asian/{mid}.htm",
        }
        try:
            txt = self._get_text(url, timeout=6.5, extra_headers=hdrs)
            data = json.loads(txt)
            raw_list = data.get("details") or []
            kind_map = {"EARLY": "早", "REAL": "即", "RUN": "滾"}
            chrono = list(reversed(raw_list))
            out = []
            for idx, item in enumerate(chrono):
                h = _safe_float(item.get("homeOdds"))
                d = _safe_float(item.get("drawOdds"))
                a = _safe_float(item.get("awayOdds"))
                k_raw = str(item.get("kind") or "REAL").upper()
                stage = kind_map.get(k_raw, "即")
                if idx == 0 and stage == "即":
                    stage = "初"
                out.append(
                    {
                        "seq": idx + 1,
                        "time": self._fmt_xinqiu_time(item.get("modifyTime")),
                        "stage": stage,
                        "home": h,
                        "line": d,
                        "line_cn": format_handicap_cn(d) if oddskind == 0 else (format_ou_cn(d) if oddskind == 1 else (f"{d:g}" if d is not None else "—")),
                        "away": a,
                    }
                )
            return out
        except Exception as exc:
            logger.debug("Xinqiu detail warning (%s/%s): %s", mid, oddsid, exc)
            return []

    def fetch_xinqiu_companies(self, mid: str, oddskind: int = 0, is_half: int = 0) -> Dict[str, Any]:
        """Fetch all Xinqiu Sports companies for a match (oddskind: 0=讓球, 1=總進球, 2=角球讓球, 3=角球大小)."""
        url = (
            f"https://m.titan007.com/HandicapDataInterface.ashx"
            f"?scheid={mid}&type=1&oddskind={oddskind}&isHalf={is_half}"
        )
        hdrs = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
            "Referer": f"https://m.titan007.com/asian/{mid}.htm",
        }
        companies: List[Dict[str, Any]] = []
        try:
            txt = self._get_text(url, timeout=6.5, extra_headers=hdrs)
            data = json.loads(txt)
            for c in data.get("companies") or []:
                cid = _safe_int(c.get("companyId"), 0)
                name = self.XINQIU_COMPANY_NAMES.get(cid) or c.get("nameEn") or c.get("nameCn") or f"莊家 #{cid}"
                lines = []
                for ln in c.get("details") or []:
                    lines.append(
                        {
                            "odds_id": str(ln.get("oddsId") or ""),
                            "num": _safe_int(ln.get("num"), 1),
                            "open_home": _safe_float(ln.get("firstHomeOdds")),
                            "open_line": _safe_float(ln.get("firstDrawOdds")),
                            "open_away": _safe_float(ln.get("firstAwayOdds")),
                            "live_home": _safe_float(ln.get("homeOdds")),
                            "live_line": _safe_float(ln.get("drawOdds")),
                            "live_away": _safe_float(ln.get("awayOdds")),
                            "updated": self._fmt_xinqiu_time(ln.get("modifyTime")),
                        }
                    )
                if lines:
                    companies.append(
                        {
                            "company_id": cid,
                            "name": name,
                            "is_hkjc": cid == 48,
                            "main_odds_id": lines[0]["odds_id"],
                            "lines": lines,
                        }
                    )
            order_rank = {48: 0, 3: 1, 1: 2, 8: 3, 47: 4, 31: 5, 12: 6, 14: 7, 17: 8, 24: 9, 35: 10, 42: 11}
            companies.sort(key=lambda x: (order_rank.get(x["company_id"], 50), x["company_id"]))
        except Exception as exc:
            logger.debug("Xinqiu companies warning (%s): %s", mid, exc)

        all_details: Dict[str, List[Dict[str, Any]]] = {}
        default_ticks: List[Dict[str, Any]] = []
        default_odds_id = ""
        if companies:
            default_odds_id = companies[0]["main_odds_id"]
            oids = [c["main_odds_id"] for c in companies if c.get("main_odds_id")]
            workers = 1 if self.config.polite_delay_enabled else 12
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {
                    pool.submit(self.fetch_xinqiu_detail, mid, oddskind, oid, is_half): oid
                    for oid in oids
                }
                for fut, oid in futs.items():
                    try:
                        all_details[oid] = fut.result()
                    except Exception:
                        all_details[oid] = []
            default_ticks = all_details.get(default_odds_id, [])

        return {
            "match_id": mid,
            "oddskind": oddskind,
            "is_half": is_half,
            "companies": companies,
            "default_odds_id": default_odds_id,
            "default_ticks": default_ticks,
            "all_details": all_details,
            "fetched_at": self._hkt_now().strftime("%H:%M:%S"),
        }

    # ------------------------------------------------------------------
    # 6. 1-SECOND ZERO-LATENCY REAL-TIME DELTA POLLER (ch_sbOdds + change2_ut + ch_sbCorner)
    # ------------------------------------------------------------------
    def poll_fast_1s_deltas(self) -> Optional[Dict[str, Any]]:
        """Ultra-fast (~150ms) 1-second delta poll against Titan007/Xinqiu incremental feeds."""
        if not self.matches:
            return None
        ts_ms = int(time.time() * 1000)
        now_hk = self._hkt_now()
        now_iso = now_hk.isoformat(sep=" ", timespec="seconds")
        time_lbl = now_hk.strftime("%H:%M:%S")
        patches: Dict[str, Dict[str, Any]] = {}
        flashes: List[Dict[str, Any]] = []
        ticks_to_db: List[Tuple[Any, ...]] = []
        match_records_to_upsert: List[MatchRecord] = []
        snapshots_to_insert: List[OddsSnapshot] = []

        def fetch_quiet(url: str) -> str:
            try:
                return self.fetcher.get_text(
                    url,
                    params={"r": f"007{ts_ms}"},
                    timeout=2.4,
                    max_retries=0,
                )
            except Exception:
                return ""

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f_odds = pool.submit(fetch_quiet, CH_SB_ODDS_ENDPOINT)
            f_live = pool.submit(fetch_quiet, CHANGE2_UT_ENDPOINT)
            f_corn = pool.submit(fetch_quiet, CH_SB_CORNER_ENDPOINT)
            odds_xml, live_xml, corn_xml = f_odds.result(), f_live.result(), f_corn.result()

        from crawler.config import MATCH_STATE_MAP
        from crawler.parser import normalize_line_str

        with self._state_lock:
            # 1) Live score / status / cards / corners delta (change2_ut.xml)
            if live_xml and "<h>" in live_xml:
                for seg in re.findall(r"<h>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</h>", live_xml):
                    d = seg.split("^")
                    if len(d) < 15:
                        continue
                    mid = d[0].strip()
                    m = self.matches.get(mid)
                    if not m:
                        continue
                    st_code = _safe_int(d[1], m["status"]["code"])
                    hs = _safe_int(d[2], m["home_score"] or 0)
                    as_ = _safe_int(d[3], m["away_score"] or 0)
                    hts = d[4].strip() if len(d) > 4 else ""
                    ats = d[5].strip() if len(d) > 5 else ""
                    hr = _safe_int(d[6], m["home_red"])
                    ar = _safe_int(d[7], m["away_red"])
                    hy = _safe_int(d[12], m["home_yellow"]) if len(d) > 12 else m["home_yellow"]
                    ay = _safe_int(d[13], m["away_yellow"]) if len(d) > 13 else m["away_yellow"]
                    hc = _safe_int(d[16], m["home_corner"] or 0) if len(d) > 16 and d[16] != "" else m["home_corner"]
                    ac = _safe_int(d[17], m["away_corner"] or 0) if len(d) > 17 and d[17] != "" else m["away_corner"]
                    ts_field = d[9].strip() if len(d) > 9 else ""
                    new_st = self._compute_status_info(
                        st_code,
                        ts_field,
                        m["kickoff"],
                        date_md=m.get("date_md", ""),
                        year_str=m.get("year", ""),
                    )

                    changed = (
                        hs != m["home_score"]
                        or as_ != m["away_score"]
                        or st_code != m["status"]["code"]
                        or hr != m["home_red"]
                        or ar != m["away_red"]
                        or hc != m["home_corner"]
                        or ac != m["away_corner"]
                        or new_st["minute"] != m["status"]["minute"]
                    )
                    if changed:
                        m["status"] = new_st
                        m["home_score"] = hs if st_code not in (0, -10, -11, -14) else None
                        m["away_score"] = as_ if st_code not in (0, -10, -11, -14) else None
                        if hts.isdigit() and ats.isdigit():
                            m["ht_score"] = f"{int(hts)}-{int(ats)}"
                        m["home_red"], m["away_red"] = hr, ar
                        m["home_yellow"], m["away_yellow"] = hy, ay
                        m["home_corner"], m["away_corner"] = hc, ac
                        patches[mid] = m

                        norm_status = MATCH_STATE_MAP.get(st_code, f"UNKNOWN_{st_code}")
                        ft_str = f"{hs}-{as_}" if st_code not in (0, -10, -11, -14) else "-"
                        ht_str = m["ht_score"] if (m["ht_score"] and norm_status != "1H") else "-"
                        rec = MatchRecord(
                            match_id=mid,
                            league=m["league_hk"],
                            kickoff_time=m.get("kickoff_iso") or new_st["kickoff_iso"],
                            home_team=m["home_hk"],
                            away_team=m["away_hk"],
                            status=norm_status,
                            ht_score=ht_str,
                            ft_score=ft_str,
                        )
                        self._match_records[mid] = rec
                        match_records_to_upsert.append(rec)

            # 2) Live Asian Handicap / 1X2 / O-U water delta (ch_sbOdds.xml)
            if odds_xml and "<h>" in odds_xml:
                m_ah = re.search(r"<a>(.*?)</a>", odds_xml)
                if m_ah:
                    for htxt in re.findall(r"<h>([^<]+)</h>", m_ah.group(1)):
                        f = htxt.split(",")
                        if len(f) < 4:
                            continue
                        mid = f[0].strip()
                        m = self.matches.get(mid)
                        if not m:
                            continue
                        ln, hw, aw = _safe_float(f[1]), _safe_float(f[2]), _safe_float(f[3])
                        ah = m["odds"]["ah"]
                        is_live_m = m["status"]["group"] == "live"
                        old_hw = ah["run_home"] if (is_live_m and ah["run_home"]) else ah["live_home"]
                        if hw is not None and aw is not None and ln is not None and (hw != old_hw or ln != ah["live_line"]):
                            if is_live_m:
                                ah["run_line"], ah["run_home"], ah["run_away"] = ln, hw, aw
                                ah["run_line_cn"] = format_handicap_cn(ln)
                            else:
                                ah["live_line"], ah["live_home"], ah["live_away"] = ln, hw, aw
                                ah["live_line_cn"] = format_handicap_cn(ln)
                                if m["status"]["group"] == "upcoming" and hw > 0 and aw > 0:
                                    snapshots_to_insert.append(
                                        OddsSnapshot(
                                            match_id=mid,
                                            bookmaker="Crown",
                                            market_type="AH",
                                            line=normalize_line_str(str(ln)),
                                            home_or_over_odds=hw,
                                            draw_odds=None,
                                            away_or_under_odds=aw,
                                            recorded_at=now_iso,
                                        )
                                    )
                            m["prediction"] = compute_prediction(m, self._detail_cache[mid][1] if mid in self._detail_cache else None)
                            patches[mid] = m
                            ticks_to_db.append((mid, ts_ms, time_lbl, "ah", "crown", hw, ln, aw, "滾球" if is_live_m else "即時"))
                            if old_hw is not None and hw != old_hw:
                                flashes.append({
                                    "match_id": mid,
                                    "time": time_lbl,
                                    "match": f"{m['home_hk']} vs {m['away_hk']}",
                                    "league": m["league_hk"],
                                    "market": "亞盤主水",
                                    "old": old_hw,
                                    "new": hw,
                                    "dir": "down" if hw < old_hw else "up",
                                })

                m_ou = re.search(r"<d>(.*?)</d>", odds_xml)
                if m_ou:
                    for htxt in re.findall(r"<h>([^<]+)</h>", m_ou.group(1)):
                        f = htxt.split(",")
                        if len(f) < 4:
                            continue
                        mid = f[0].strip()
                        m = self.matches.get(mid)
                        if not m:
                            continue
                        ln, ow, uw = _safe_float(f[1]), _safe_float(f[2]), _safe_float(f[3])
                        ou = m["odds"]["ou"]
                        is_live_m = m["status"]["group"] == "live"
                        old_ow = ou["run_over"] if (is_live_m and ou["run_over"]) else ou["live_over"]
                        if ow is not None and uw is not None and ln is not None and (ow != old_ow or ln != ou["live_line"]):
                            if is_live_m:
                                ou["run_line"], ou["run_over"], ou["run_under"] = ln, ow, uw
                            else:
                                ou["live_line"], ou["live_over"], ou["live_under"] = ln, ow, uw
                                ou["live_line_cn"] = format_ou_cn(ln)
                                if m["status"]["group"] == "upcoming" and ow > 0 and uw > 0:
                                    snapshots_to_insert.append(
                                        OddsSnapshot(
                                            match_id=mid,
                                            bookmaker="Crown",
                                            market_type="OU",
                                            line=normalize_line_str(str(ln)),
                                            home_or_over_odds=ow,
                                            draw_odds=None,
                                            away_or_under_odds=uw,
                                            recorded_at=now_iso,
                                        )
                                    )
                            m["prediction"] = compute_prediction(m, self._detail_cache[mid][1] if mid in self._detail_cache else None)
                            patches[mid] = m
                            ticks_to_db.append((mid, ts_ms, time_lbl, "ou", "crown", ow, ln, uw, "滾球" if is_live_m else "即時"))
                            if old_ow is not None and ow != old_ow:
                                flashes.append({
                                    "match_id": mid,
                                    "time": time_lbl,
                                    "match": f"{m['home_hk']} vs {m['away_hk']}",
                                    "league": m["league_hk"],
                                    "market": "大球水位",
                                    "old": old_ow,
                                    "new": ow,
                                    "dir": "down" if ow < old_ow else "up",
                                })

            if patches or flashes:
                self.last_sync_epoch = time.time()
                self.last_sync_iso = now_hk.strftime("%Y-%m-%d %H:%M:%S HKT")
                if flashes:
                    self.recent_changes = (flashes + self.recent_changes)[:35]

        if match_records_to_upsert:
            self.storage.upsert_matches(match_records_to_upsert)
        if snapshots_to_insert:
            self.storage.insert_odds_snapshots(
                snapshots_to_insert,
                min_interval_seconds=self.config.min_snapshot_interval_seconds,
            )

        if ticks_to_db:
            with self._db_lock:
                conn = sqlite3.connect(self.db_path, timeout=10.0)
                try:
                    conn.executemany(
                        "INSERT INTO odds_ticks (match_id, epoch_ms, time_label, market, bookmaker, v1, line, v2, stage) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        ticks_to_db,
                    )
                    conn.commit()
                finally:
                    conn.close()

        if patches or flashes:
            delta_msg = {
                "type": "delta",
                "updated_at": self.last_sync_iso,
                "patches": list(patches.values()),
                "flashes": flashes,
            }
            self._broadcast_sse(delta_msg)
            return delta_msg
        return None

    # ------------------------------------------------------------------
    # 7. SSE LIVE STREAM SUBSCRIPTION HELPERS
    # ------------------------------------------------------------------
    def subscribe_sse(self, queue_obj: Any) -> None:
        with self._state_lock:
            self._subscribers.append(queue_obj)

    def unsubscribe_sse(self, queue_obj: Any) -> None:
        with self._state_lock:
            if queue_obj in self._subscribers:
                self._subscribers.remove(queue_obj)

    def _broadcast_sse(self, msg: Dict[str, Any]) -> None:
        with self._state_lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(msg)
            except Exception:
                pass


# ------------------------------------------------------------------
# 8. STANDALONE CLI ENTRYPOINT (POLITE JITTER + ANTI-LEAKAGE SQLITE)
# ------------------------------------------------------------------
def _inspect_sqlite_db(db_path: Path, limit: int = 5) -> None:
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return
    storage = SQLiteStorage(db_path)
    summary = storage.get_db_summary()
    print(f"\n=== Yuce SQLite Database Summary ({db_path}) ===")
    print(f"Total matches: {summary['total_matches']} | By status: {summary['matches_by_status']}")
    print(f"Total odds_snapshots: {summary['total_odds_snapshots']} | By bookmaker: {summary['snapshots_by_bookmaker']}")

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        print(f"\n=== Sample Matches (Top {limit}) ===")
        for r in conn.execute(
            """
            SELECT match_id, league, kickoff_time, home_team, away_team, status, ht_score, ft_score
            FROM matches
            ORDER BY CASE WHEN status = 'FT' THEN 0 ELSE 1 END, kickoff_time ASC
            LIMIT ?
            """,
            (limit,),
        ):
            print(" ", dict(r))

        print(f"\n=== Sample Anti-Leakage Odds Snapshots (Top {limit}) ===")
        for r in conn.execute(
            """
            SELECT match_id, bookmaker, market_type, line,
                   home_or_over_odds, draw_odds, away_or_under_odds, recorded_at
            FROM odds_snapshots
            ORDER BY recorded_at DESC, match_id ASC
            LIMIT ?
            """,
            (limit,),
        ):
            print(" ", dict(r))
    finally:
        conn.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="球探預測 Pro — 獨立爬蟲與 SQLite 防數據洩漏入庫工具"
    )
    parser.add_argument("--db", type=Path, default=Path(DB_PATH), help="SQLite 路徑 (預設: data/yuce_odds.db)")
    parser.add_argument("--log", type=Path, default=Path(LOG_PATH), help="日誌路徑 (預設: logs/scraper.log)")
    parser.add_argument(
        "--bookmakers",
        type=str,
        default="3,8,1,31",
        help=f"莊家 ID 列表，逗號分隔 (支援: {', '.join(f'{k}={v}' for k, v in sorted(BOOKMAKERS.items()))})",
    )
    parser.add_argument("--min-delay", type=float, default=1.5, help="最小隨機延遲秒數 (預設: 1.5)")
    parser.add_argument("--max-delay", type=float, default=4.0, help="最大隨機延遲秒數 (預設: 4.0)")
    parser.add_argument("--min-interval", type=int, default=1800, help="賠率未變動時最小新增快照間隔秒數 (預設: 1800)")
    parser.add_argument("--include-inplay", action="store_true", help="額外寫入滾球快照至 *_INPLAY 市場類型")
    parser.add_argument("--with-hkjc-scan", action="store_true", help="同時逐場掃描香港馬會 (ID=432) 1X2 賠率")
    parser.add_argument("--archive-date", action="append", dest="archive_dates", help="補抓指定 YYYYMMDD 完場歷史賽果")
    parser.add_argument("--loop-seconds", type=int, default=0, help="若 > 0，每隔 N 秒持續執行輪詢")
    parser.add_argument("--inspect-only", action="store_true", help="僅檢視現有 SQLite 統計與樣本數據")
    args = parser.parse_args(argv)

    if args.inspect_only:
        _inspect_sqlite_db(args.db)
        return 0

    bm_ids = tuple(int(x.strip()) for x in args.bookmakers.split(",") if x.strip())
    cfg = ScraperConfig(
        db_path=args.db,
        log_path=args.log,
        bookmaker_ids=bm_ids,
        polite_delay_enabled=True,
        min_delay_seconds=args.min_delay,
        max_delay_seconds=args.max_delay,
        min_snapshot_interval_seconds=args.min_interval,
        include_inplay_odds=args.include_inplay,
    )
    eng = Titan007Engine(config=cfg, polite_delay=True)
    while True:
        eng.sync_all_matches(skip_hkjc_scan=not args.with_hkjc_scan)
        if args.archive_dates:
            eng.backfill_archive_dates(args.archive_dates)
        logger.info("CLI scrape pass completed: %s", eng.last_db_write_summary)
        if args.loop_seconds <= 0:
            break
        logger.info("Sleeping %ds before next cycle...", args.loop_seconds)
        time.sleep(args.loop_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
