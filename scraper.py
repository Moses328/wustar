#!/usr/bin/env python3
"""
Titan007 (球探體育) + HKJC (香港賽馬會) Real-Time Scraper & Continuous Water-Level Tracker
Scrapes live outer-market matches, opening-to-live Asian Handicap / 1X2 / Over-Under / Corner
water levels, multi-bookmaker feeds (Crown, Bet365, Macauslot, SBO, Ladbrokes, Easybets, HKJC),
recent form & H2H panlu records, tactical pitch lineups, player market values, injuries, and tech stats.
"""

import concurrent.futures
import datetime
import html as html_lib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from predictor import compute_prediction, format_handicap_cn, format_ou_cn

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://live.titan007.com/",
    "Accept-Language": "zh-HK,zh-TW;q=0.9,zh;q=0.8,en;q=0.7",
}

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DB_PATH = os.path.join(DATA_DIR, "yuce_odds.db")

BOOKMAKER_XML_MAP = {
    "crown": (3, "皇冠 Crown"),
    "bet365": (8, "Bet365"),
    "macauslot": (1, "澳彩 Macauslot"),
    "sbo": (31, "利記 SBOBET"),
    "ladbrokes": (4, "立博 Ladbrokes"),
    "easybets": (12, "易勝博 Easybets"),
    "vcbet": (14, "韋德 VCbet"),
    "tenbet": (22, "10BET"),
    "yinghe": (35, "盈禾 Yinghe"),
    "eighteenbet": (42, "18Bet"),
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


def _http_get(url: str, timeout: float = 7.5, extra_headers: Optional[Dict[str, str]] = None) -> bytes:
    hdrs = dict(HEADERS)
    if extra_headers:
        hdrs.update(extra_headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class Titan007Engine:
    def __init__(self) -> None:
        os.makedirs(DATA_DIR, exist_ok=True)
        self._db_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._init_db()

        self.simp_to_hk: Dict[str, str] = {}
        self.matches: Dict[str, Dict[str, Any]] = {}
        self.match_order: List[str] = []
        self.match_date_label: str = ""
        self.last_sync_epoch: float = 0.0
        self.last_sync_iso: str = ""
        self.sync_count: int = 0
        self.recent_changes: List[Dict[str, Any]] = []

        # Per-match 1x2d header cache: match_id -> (fetched_ts, parsed_dict)
        self._1x2_header_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._load_persisted_hkjc_cache()
        # Per-match deep detail cache: match_id -> (fetched_ts, detail_dict)
        self._detail_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        # Last known live water state for change detection
        self._prev_waters: Dict[str, Tuple[Any, ...]] = {}
        # SSE subscribers
        self._subscribers: List[Any] = []

    def _init_db(self) -> None:
        with self._db_lock:
            conn = sqlite3.connect(DB_PATH)
            try:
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
            conn = sqlite3.connect(DB_PATH)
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

    def _compute_status_info(self, status_code: int, ts_field: str, kickoff_hm: str) -> Dict[str, Any]:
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
        kickoff_epoch = 0

        if ts_field:
            parts = [p.strip() for p in ts_field.split(",")]
            if len(parts) >= 6:
                try:
                    yr = int(parts[0])
                    # Titan007 bfdata uses JS 0-indexed month (11 = December)
                    mo_raw = int(parts[1])
                    mo = mo_raw + 1 if 0 <= mo_raw <= 11 else max(1, min(12, mo_raw))
                    dy, hh, mm, ss = int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])
                    tz_hk = datetime.timezone(datetime.timedelta(hours=8))
                    dt = datetime.datetime(yr, mo, dy, hh, mm, ss, tzinfo=tz_hk)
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
            "kickoff_epoch": kickoff_epoch,
        }

    # ------------------------------------------------------------------
    # 1. BULK DAILY OUTER-MARKET SCRAPER (bfdata_ut.js + sbOdds + goal XMLs + sbCorner)
    # ------------------------------------------------------------------
    def _fetch_bfdata(self) -> Tuple[str, List[Dict[str, Any]]]:
        ts_ms = int(time.time() * 1000)
        raw = _http_get(f"https://bf.titan007.com/vbsxml/bfdata_ut.js?r=007{ts_ms}", timeout=8.5)
        txt = raw.decode("utf-8", errors="ignore")

        m_date = re.search(r'var\s+matchdate="([^"]+)"', txt)
        date_label = m_date.group(1) if m_date else self._hkt_now().strftime("%m月%d日")

        rows = re.findall(r'A\[\d+\]="([^"]+)"', txt)
        parsed: List[Dict[str, Any]] = []

        for row in rows:
            cols = row.split("^")
            if len(cols) < 39:
                continue
            mid = cols[0].strip()
            if not mid.isdigit():
                continue

            lg_cn = cols[2].strip()
            lg_hk = (cols[3].strip() or lg_cn)
            lg_en = cols[4].strip()

            home_cn = re.sub(r"<[^>]+>", "", cols[5]).strip()
            home_hk = re.sub(r"<[^>]+>", "", cols[6]).strip() or home_cn
            home_en = cols[7].strip()

            away_cn = re.sub(r"<[^>]+>", "", cols[8]).strip()
            away_hk = re.sub(r"<[^>]+>", "", cols[9]).strip() or away_cn
            away_en = cols[10].strip()

            # Register Simplified -> HK Cantonese mappings
            if lg_cn and lg_hk:
                self.simp_to_hk[lg_cn] = lg_hk
            if home_cn and home_hk:
                self.simp_to_hk[home_cn] = home_hk
            if away_cn and away_hk:
                self.simp_to_hk[away_cn] = away_hk

            status_code = _safe_int(cols[13], 0)
            st_info = self._compute_status_info(status_code, cols[12], cols[11].strip())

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
                    "date_md": cols[36].strip() if len(cols) > 36 else "",
                    "kickoff": cols[11].strip(),
                    "status": st_info,
                    "home_score": _safe_int(cols[14], 0) if status_code != 0 else None,
                    "away_score": _safe_int(cols[15], 0) if status_code != 0 else None,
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
        return date_label, parsed

    def _fetch_sb_odds(self) -> Dict[str, Dict[str, Any]]:
        ts_ms = int(time.time() * 1000)
        raw = _http_get(f"https://live.titan007.com/vbsxml/sbOddsData.js?r=007{ts_ms}", timeout=8.0)
        txt = raw.decode("utf-8", errors="ignore")
        out: Dict[str, Dict[str, Any]] = {}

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
                    "live_under": ht_ou[5] if len(ht_ou) > 5 else None,
                },
            }
        return out

    def _fetch_single_goal_xml(self, key: str, cid: int, label: str) -> Tuple[str, Dict[str, Dict[str, Any]]]:
        ts_ms = int(time.time() * 1000)
        res: Dict[str, Dict[str, Any]] = {}
        try:
            raw = _http_get(f"https://live.titan007.com/vbsxml/goal{cid}.xml?r=007{ts_ms}", timeout=6.5)
            if not raw:
                return key, res
            root = ET.fromstring(raw.decode("utf-8", errors="ignore"))
            for m_node in root.findall(".//m"):
                if not m_node.text:
                    continue
                d = m_node.text.split(",")
                if len(d) < 13:
                    continue
                mid = d[0].strip()
                ah_line = _safe_float(d[2])
                ah_h = _safe_float(d[3])
                ah_a = _safe_float(d[4])
                eu_h = _safe_float(d[6])
                eu_d = _safe_float(d[7])
                eu_a = _safe_float(d[8])
                ou_line = _safe_float(d[10])
                ou_o = _safe_float(d[11])
                ou_u = _safe_float(d[12])
                open_ah_line = _safe_float(d[-2]) if len(d) >= 16 else ah_line
                open_ou_line = _safe_float(d[-1]) if len(d) >= 16 else ou_line
                res[mid] = {
                    "id": cid,
                    "name": label,
                    "ah_open_line": open_ah_line,
                    "ah_live_line": ah_line,
                    "ah_live_line_cn": format_handicap_cn(ah_line),
                    "ah_home": ah_h,
                    "ah_away": ah_a,
                    "eu_live": [eu_h, eu_d, eu_a] if (eu_h and eu_d and eu_a) else None,
                    "ou_open_line": open_ou_line,
                    "ou_live_line": ou_line,
                    "ou_over": ou_o,
                    "ou_under": ou_u,
                }
        except Exception:
            pass
        return key, res

    def _fetch_corner_odds(self) -> Dict[str, Dict[str, Any]]:
        ts_ms = int(time.time() * 1000)
        out: Dict[str, Dict[str, Any]] = {}
        try:
            raw = _http_get(f"https://live.titan007.com/vbsxml/sbCorner.js?r=007{ts_ms}", timeout=6.5)
            txt = raw.decode("utf-8", errors="ignore")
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
        except Exception:
            pass
        return out

    # ------------------------------------------------------------------
    # 2. FAST PARALLEL HTTP-206 SCANNER FOR HKJC (香港馬會 ID=432) & 1X2 HEADERS
    # ------------------------------------------------------------------
    def _scan_one_1x2_header(self, mid: str) -> Tuple[str, Dict[str, Any]]:
        info: Dict[str, Any] = {"is_hkjc": False, "hkjc": None, "jc_official": None}
        try:
            raw = _http_get(
                f"https://1x2d.titan007.com/{mid}.js",
                timeout=4.5,
                extra_headers={"Range": "bytes=0-11000"},
            )
            txt = raw.decode("utf-8", errors="ignore")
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
        with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
            for mid, res in pool.map(self._scan_one_1x2_header, todo):
                self._1x2_header_cache[mid] = (now, res)
                rows_to_save.append((mid, now, json.dumps(res, ensure_ascii=False)))

        if rows_to_save:
            with self._db_lock:
                conn = sqlite3.connect(DB_PATH)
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
            conn = sqlite3.connect(DB_PATH)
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

    def sync_all_matches(self, force_hkjc_refresh: bool = False) -> Dict[str, Any]:
        """Full live poll across Titan007 match feed, Asian Handicap/O-U waters, 6 bookmakers & HKJC."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            f_bf = pool.submit(self._fetch_bfdata)
            f_sb = pool.submit(self._fetch_sb_odds)
            f_cn = pool.submit(self._fetch_corner_odds)
            f_books = [
                pool.submit(self._fetch_single_goal_xml, k, cid, lbl)
                for k, (cid, lbl) in BOOKMAKER_XML_MAP.items()
            ]

            date_label, raw_matches = f_bf.result()
            sb_map = f_sb.result()
            corner_map = f_cn.result()
            book_maps = {k: res for k, res in (fb.result() for fb in f_books)}

        # Scan / refresh HKJC (ID=432) coverage across matches
        all_ids = [m["id"] for m in raw_matches]
        self._refresh_hkjc_headers(all_ids, force_hkjc_refresh=force_hkjc_refresh)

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
                        "run": None,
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

    def get_overview_payload(self) -> Dict[str, Any]:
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
            raw = _http_get(f"https://1x2d.titan007.com/{mid}.js", timeout=8.5)
            txt = raw.decode("utf-8", errors="ignore")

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
                    # Titan007 orders gameDetail newest -> oldest; reverse to chronological (初盤 -> 即時)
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

            # Sort: HKJC first, major outer books next, then other outer books with most ticks first
            parsed_books.sort(key=lambda pair: (pair[0], -len(result["histories"].get(pair[1]["key"], []))))
            result["bookmakers"] = [b for _, b in parsed_books]
        except Exception:
            pass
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
            raw = _http_get(f"https://bf.titan007.com/panlu/{mid}cn.htm", timeout=7.5)
            txt = raw.decode("gb18030", errors="ignore")

            m_ids = re.search(r"var\s+hometeamid\s*=\s*(\d+)\s*,\s*guestteamid\s*=\s*(\d+)", txt)
            h_tid = int(m_ids.group(1)) if m_ids else -1
            g_tid = int(m_ids.group(2)) if m_ids else -2

            rows = []
            for m in re.finditer(r"a\[\d+\]\s*=\s*\[(.*?)\];", txt):
                body = m.group(1)
                # Parse JS literal list safely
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
                        # Titan007 positive line = home team gives handicap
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

            # Include H2H matches inside recent form if standalone recent rows < 10
            if len(home_raw) < 10:
                home_raw = [r for r in rows if (r["home_tid"] == h_tid or r["away_tid"] == h_tid)]
            if len(away_raw) < 10:
                away_raw = [r for r in rows if (r["home_tid"] == g_tid or r["away_tid"] == g_tid)]

            out["h2h"], out["h2h_summary"] = summarize_for_team(h_tid, h2h_raw)
            out["home_recent"], out["home_summary"] = summarize_for_team(h_tid, home_raw)
            out["away_recent"], out["away_summary"] = summarize_for_team(g_tid, away_raw)
        except Exception:
            pass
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
            raw = _http_get(f"https://live.titan007.com/detail/{mid}cn.htm", timeout=8.0)
            txt = raw.decode("utf-8", errors="ignore")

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
            conn = sqlite3.connect(DB_PATH)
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
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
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

        # Always attach fresh real-time SQLite water ticks + recomputed 6-factor prediction!
        det["recorded_ticks"] = self._get_sqlite_ticks(mid)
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
            tz_hk = datetime.timezone(datetime.timedelta(hours=8))
            dt = datetime.datetime.fromtimestamp(ts, tz=tz_hk)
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
            raw = _http_get(url, timeout=6.5, extra_headers=hdrs)
            data = json.loads(raw.decode("utf-8", errors="ignore"))
            raw_list = data.get("details") or []
            kind_map = {"EARLY": "早", "REAL": "即", "RUN": "滾"}
            # Xinqiu returns newest -> oldest; compute chronological seq & step deltas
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
        except Exception:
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
            raw = _http_get(url, timeout=6.5, extra_headers=hdrs)
            data = json.loads(raw.decode("utf-8", errors="ignore"))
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
            # Pin HKJC (48) first, then Crown (3), Macauslot (1), Bet365 (8), Pinnacle (47), then others
            order_rank = {48: 0, 3: 1, 1: 2, 8: 3, 47: 4, 31: 5, 12: 6, 14: 7, 17: 8, 24: 9, 35: 10, 42: 11}
            companies.sort(key=lambda x: (order_rank.get(x["company_id"], 50), x["company_id"]))
        except Exception:
            pass

        all_details: Dict[str, List[Dict[str, Any]]] = {}
        default_ticks: List[Dict[str, Any]] = []
        default_odds_id = ""
        if companies:
            default_odds_id = companies[0]["main_odds_id"]
            oids = [c["main_odds_id"] for c in companies if c.get("main_odds_id")]
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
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
        time_lbl = now_hk.strftime("%H:%M:%S")
        patches: Dict[str, Dict[str, Any]] = {}
        flashes: List[Dict[str, Any]] = []
        ticks_to_db: List[Tuple[Any, ...]] = []

        def fetch_quiet(url: str) -> str:
            try:
                return _http_get(url, timeout=2.2).decode("utf-8", errors="ignore")
            except Exception:
                return ""

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f_odds = pool.submit(fetch_quiet, f"https://live.titan007.com/vbsxml/ch_sbOdds.xml?r=007{ts_ms}")
            f_live = pool.submit(fetch_quiet, f"https://live.titan007.com/vbsxml/change2_ut.xml?r=007{ts_ms}")
            f_corn = pool.submit(fetch_quiet, f"https://live.titan007.com/vbsxml/ch_sbCorner.xml?r=007{ts_ms}")
            odds_xml, live_xml, corn_xml = f_odds.result(), f_live.result(), f_corn.result()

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
                    hr = _safe_int(d[6], m["home_red"])
                    ar = _safe_int(d[7], m["away_red"])
                    hy = _safe_int(d[12], m["home_yellow"]) if len(d) > 12 else m["home_yellow"]
                    ay = _safe_int(d[13], m["away_yellow"]) if len(d) > 13 else m["away_yellow"]
                    hc = _safe_int(d[16], m["home_corner"] or 0) if len(d) > 16 and d[16] != "" else m["home_corner"]
                    ac = _safe_int(d[17], m["away_corner"] or 0) if len(d) > 17 and d[17] != "" else m["away_corner"]
                    ts_field = d[9].strip() if len(d) > 9 else ""
                    new_st = self._compute_status_info(st_code, ts_field, m["kickoff"])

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
                        m["home_score"] = hs if st_code != 0 else None
                        m["away_score"] = as_ if st_code != 0 else None
                        m["home_red"], m["away_red"] = hr, ar
                        m["home_yellow"], m["away_yellow"] = hy, ay
                        m["home_corner"], m["away_corner"] = hc, ac
                        patches[mid] = m

            # 2) Live Asian Handicap / 1X2 / O-U water delta (ch_sbOdds.xml)
            if odds_xml and "<h>" in odds_xml:
                # <a> = Asian Handicap full, <o> = 1X2 full, <d> = O/U full (first occurrence of each tag)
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
                        if hw is not None and (hw != old_hw or ln != ah["live_line"]):
                            if is_live_m:
                                ah["run_line"], ah["run_home"], ah["run_away"] = ln, hw, aw
                                ah["run_line_cn"] = format_handicap_cn(ln)
                            else:
                                ah["live_line"], ah["live_home"], ah["live_away"] = ln, hw, aw
                                ah["live_line_cn"] = format_handicap_cn(ln)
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
                        if ow is not None and (ow != old_ow or ln != ou["live_line"]):
                            if is_live_m:
                                ou["run_line"], ou["run_over"], ou["run_under"] = ln, ow, uw
                            else:
                                ou["live_line"], ou["live_over"], ou["live_under"] = ln, ow, uw
                                ou["live_line_cn"] = format_ou_cn(ln)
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

        if ticks_to_db:
            with self._db_lock:
                conn = sqlite3.connect(DB_PATH)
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
