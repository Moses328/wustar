#!/usr/bin/env python3
"""
API-Football (v3.football.api-sports.io) Official Data Provider for Yuce (球探預測 Pro)
- Quota-smart batch fetching:
    1. GET /fixtures?date=YYYY-MM-DD&timezone=Asia/Hong_Kong (1 request for entire HKT day)
    2. GET /odds?date=YYYY-MM-DD&page=N (multi-bookmaker 1X2, Asian Handicap, Over/Under)
    3. Optional deep details (/fixtures/lineups, /injuries, /fixtures/headtohead) for top matches
- Persists opening -> live odds ticks into SQLite so repeated runs track water-level movement
- Outputs the exact same {overview, details, xinqiu} schema consumed by app.js & predictor.py
"""

from __future__ import annotations

import datetime
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from predictor import compute_prediction, format_handicap_cn, format_ou_cn

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(ROOT_DIR, "data", "yuce_odds.db")
HK_TZ = datetime.timezone(datetime.timedelta(hours=8))

LEAGUE_ZH_MAP: Dict[int, Tuple[str, str, str]] = {
    39: ("英超", "英超", "#ef4444"),
    40: ("英冠", "英冠", "#f97316"),
    41: ("英甲", "英甲", "#f59e0b"),
    42: ("英乙", "英乙", "#eab308"),
    140: ("西甲", "西甲", "#dc2626"),
    78: ("德甲", "德甲", "#b91c1c"),
    135: ("意甲", "意甲", "#2563eb"),
    61: ("法甲", "法甲", "#1d4ed8"),
    2: ("歐聯", "欧冠", "#0284c7"),
    3: ("歐霸", "欧联", "#ea580c"),
    848: ("歐協聯", "欧协联", "#16a34a"),
    94: ("葡超", "葡超", "#0d9488"),
    88: ("荷甲", "荷甲", "#f97316"),
    179: ("蘇超", "苏超", "#0f766e"),
    188: ("澳職", "澳超", "#f59e0b"),
    189: ("澳女聯", "澳女联", "#ec4899"),
    98: ("日職", "日职联", "#e11d48"),
    292: ("韓職", "韩K联", "#2563eb"),
    307: ("沙地聯", "沙特联", "#15803d"),
    301: ("阿聯酋超", "阿联酋超", "#059669"),
    233: ("埃及超", "埃及超", "#d97706"),
}

FOCUS_LEAGUE_IDS = {2, 3, 39, 40, 61, 78, 88, 94, 98, 135, 140, 179, 188, 189, 292, 307, 848}

BOOKMAKER_DISPLAY: Dict[str, str] = {
    "bet365": "Bet365",
    "pinnacle": "平博 Pinnacle",
    "william hill": "威廉希爾",
    "1xbet": "1xBet",
    "marathonbet": "馬拉松 Marathon",
    "bwin": "Bwin",
    "unibet": "優德 Unibet",
    "sbobet": "利記 SBOBET",
    "188bet": "金寶博 188Bet",
    "10bet": "10BET",
    "dafabet": "大發 Dafabet",
    "betfair": "必發 Betfair",
    "ladbrokes": "立博 Ladbrokes",
    "interwetten": "Interwetten",
}


def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(str(val).strip())
    except (ValueError, TypeError):
        return None


def _parse_ah_value(raw_val: str) -> Tuple[Optional[str], Optional[float]]:
    """Parse API-Football Asian Handicap value like 'Home -0.5' or 'Away +0.5'."""
    s = str(raw_val or "").strip()
    parts = s.split()
    if len(parts) < 2:
        return None, None
    side = parts[0].lower()
    num = _safe_float(parts[1])
    if side in ("home", "away") and num is not None:
        return side, num
    return None, None


def _parse_ou_value(raw_val: str) -> Tuple[Optional[str], Optional[float]]:
    """Parse API-Football Goals Over/Under value like 'Over 2.5' or 'Under 2.5'."""
    s = str(raw_val or "").strip()
    parts = s.split()
    if len(parts) < 2:
        return None, None
    side = parts[0].lower()
    num = _safe_float(parts[1])
    if side in ("over", "under") and num is not None:
        return side, num
    return None, None


class ApiFootballProvider:
    """Official API-Football v3 provider with SQLite opening->live odds tracking."""

    def __init__(self, api_key: str, host: str = "v3.football.api-sports.io") -> None:
        self.api_key = api_key.strip()
        self.host = host.strip() or "v3.football.api-sports.io"
        self.base_url = f"https://{self.host}"
        self.requests_used = 0
        self._init_db()

    def _init_db(self) -> None:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS api_football_ticks (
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
                "CREATE INDEX IF NOT EXISTS idx_af_ticks ON api_football_ticks(match_id, market, bookmaker, epoch_ms)"
            )
            conn.commit()
        finally:
            conn.close()

    def _get(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        qs = urllib.parse.urlencode(params)
        url = f"{self.base_url}{endpoint}?{qs}"
        headers = {"Accept": "application/json"}
        if "rapidapi" in self.host:
            headers["x-rapidapi-key"] = self.api_key
            headers["x-rapidapi-host"] = self.host
        else:
            headers["x-apisports-key"] = self.api_key

        req = urllib.request.Request(url, headers=headers, method="GET")
        self.requests_used += 1
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        if data.get("errors"):
            errs = data["errors"]
            if isinstance(errs, dict) and errs:
                raise RuntimeError(f"API-Football error: {errs}")
            if isinstance(errs, list) and errs:
                raise RuntimeError(f"API-Football error: {errs}")
        return data

    @staticmethod
    def _map_status(st: Dict[str, Any], kickoff_dt: Optional[datetime.datetime]) -> Dict[str, Any]:
        short = str(st.get("short") or "NS").upper()
        elapsed = st.get("elapsed")
        kickoff_hm = kickoff_dt.strftime("%H:%M") if kickoff_dt else ""
        kickoff_iso = kickoff_dt.isoformat() if kickoff_dt else ""
        kickoff_epoch = int(kickoff_dt.timestamp()) if kickoff_dt else 0

        if short in ("1H", "2H", "ET", "P", "BT", "LIVE"):
            grp = "live"
            code = 1 if short == "1H" else (3 if short == "2H" else 4)
            minute = f"{elapsed}'" if elapsed else short
            prefix = "上半場" if short == "1H" else ("下半場" if short == "2H" else "進行中")
            label = f"{prefix} {minute}"
        elif short == "HT":
            grp, code, minute, label = "live", 2, "HT", "半場休息"
        elif short in ("FT", "AET", "PEN"):
            grp, code, minute, label = "finished", -1, "", "完場"
        elif short in ("PST", "CANC", "ABD", "TBD", "SUSP", "INT"):
            grp, code, minute, label = "postponed", -14, "", "推遲/待定"
        else:
            grp, code, minute, label = "upcoming", 0, "", "未開賽"

        return {
            "code": code,
            "group": grp,
            "label": label,
            "minute": minute,
            "kickoff_hm": kickoff_hm,
            "kickoff_iso": kickoff_iso,
            "kickoff_epoch": kickoff_epoch,
        }

    def _fetch_odds_by_date(self, date_ymd: str, max_pages: int = 6) -> Dict[str, Dict[str, Any]]:
        """Batch fetch pre-match multi-bookmaker odds for an entire date."""
        out: Dict[str, Dict[str, Any]] = {}
        page = 1
        while page <= max_pages:
            try:
                payload = self._get("/odds", {"date": date_ymd, "timezone": "Asia/Hong_Kong", "page": page})
            except Exception:
                break
            rows = payload.get("response") or []
            for item in rows:
                fix = item.get("fixture") or {}
                mid = str(fix.get("id") or "")
                if not mid:
                    continue
                books_parsed: Dict[str, Dict[str, Any]] = {}
                for bk in item.get("bookmakers") or []:
                    raw_name = str(bk.get("name") or "").strip()
                    key = raw_name.lower().replace(" ", "")
                    disp = BOOKMAKER_DISPLAY.get(raw_name.lower(), raw_name)
                    b_rec: Dict[str, Any] = {
                        "id": bk.get("id"),
                        "key": key,
                        "name": disp,
                        "eu": None,
                        "ah": None,
                        "ou": None,
                    }
                    for bet in bk.get("bets") or []:
                        bname = str(bet.get("name") or "").lower()
                        vals = bet.get("values") or []
                        if bname == "match winner":
                            h = d = a = None
                            for v in vals:
                                lbl = str(v.get("value") or "").lower()
                                odd = _safe_float(v.get("odd"))
                                if lbl == "home":
                                    h = odd
                                elif lbl == "draw":
                                    d = odd
                                elif lbl == "away":
                                    a = odd
                            if h and d and a:
                                b_rec["eu"] = [h, d, a]
                        elif bname == "asian handicap":
                            ah_pairs: Dict[float, Dict[str, float]] = {}
                            for v in vals:
                                side, line = _parse_ah_value(v.get("value"))
                                odd = _safe_float(v.get("odd"))
                                if side and line is not None and odd:
                                    # API-Football expresses Home -0.5 / Away +0.5; canonical home line is -line for away
                                    canon = line if side == "home" else -line
                                    ah_pairs.setdefault(canon, {})[side] = odd
                            # Pick true main line closest to balanced ~1.90 decimal odds (0.90 HK water)
                            best_line = None
                            best_score = 999.0
                            for ln, mp in ah_pairs.items():
                                if "home" in mp and "away" in mp:
                                    if mp["home"] < 1.35 or mp["away"] < 1.35:
                                        continue
                                    score = abs(mp["home"] - 1.90) + abs(mp["away"] - 1.90)
                                    if score < best_score:
                                        best_score = score
                                        best_line = (ln, round(max(0.01, mp["home"] - 1.0), 2), round(max(0.01, mp["away"] - 1.0), 2))
                            if best_line:
                                b_rec["ah"] = best_line
                        elif bname == "goals over/under":
                            ou_pairs: Dict[float, Dict[str, float]] = {}
                            for v in vals:
                                side, line = _parse_ou_value(v.get("value"))
                                odd = _safe_float(v.get("odd"))
                                if side and line is not None and odd:
                                    ou_pairs.setdefault(line, {})[side] = odd
                            best_ou = None
                            best_score = 999.0
                            for ln, mp in ou_pairs.items():
                                if "over" in mp and "under" in mp:
                                    if mp["over"] < 1.35 or mp["under"] < 1.35:
                                        continue
                                    score = abs(mp["over"] - 1.90) + abs(mp["under"] - 1.90)
                                    if score < best_score:
                                        best_score = score
                                        best_ou = (ln, round(max(0.01, mp["over"] - 1.0), 2), round(max(0.01, mp["under"] - 1.0), 2))
                            if best_ou:
                                b_rec["ou"] = best_ou
                    if b_rec["eu"] or b_rec["ah"] or b_rec["ou"]:
                        books_parsed[key] = b_rec
                if books_parsed:
                    out[mid] = books_parsed

            paging = payload.get("paging") or {}
            total_pages = int(paging.get("total") or 1)
            if page >= total_pages:
                break
            page += 1
        return out

    def _record_and_load_ticks(self, mid: str, books: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """Persist opening->live ticks into SQLite and return Xinqiu-compatible split-pane payloads."""
        now_ms = int(time.time() * 1000)
        time_lbl = datetime.datetime.now(HK_TZ).strftime("%m-%d %H:%M")

        conn = sqlite3.connect(DB_PATH)
        try:
            cur = conn.execute(
                "SELECT market, bookmaker, v1, line, v2, time_label, stage FROM api_football_ticks WHERE match_id=? ORDER BY epoch_ms ASC",
                (mid,),
            )
            existing: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
            for mkt, bk, v1, ln, v2, tlbl, stg in cur.fetchall():
                existing.setdefault((mkt, bk), []).append(
                    {"time": tlbl, "home": v1, "line": ln, "away": v2, "stage": stg}
                )

            inserts = []
            for key, b in books.items():
                if b.get("ah"):
                    ln, h, a = b["ah"]
                    hist = existing.get(("ah", key), [])
                    if not hist or hist[-1]["home"] != h or hist[-1]["line"] != ln or hist[-1]["away"] != a:
                        stg = "初" if not hist else "即"
                        inserts.append((mid, now_ms, time_lbl, "ah", key, h, ln, a, stg))
                        existing.setdefault(("ah", key), []).append(
                            {"time": time_lbl, "home": h, "line": ln, "away": a, "stage": stg}
                        )
                if b.get("ou"):
                    ln, o, u = b["ou"]
                    hist = existing.get(("ou", key), [])
                    if not hist or hist[-1]["home"] != o or hist[-1]["line"] != ln or hist[-1]["away"] != u:
                        stg = "初" if not hist else "即"
                        inserts.append((mid, now_ms, time_lbl, "ou", key, o, ln, u, stg))
                        existing.setdefault(("ou", key), []).append(
                            {"time": time_lbl, "home": o, "line": ln, "away": u, "stage": stg}
                        )
            if inserts:
                conn.executemany(
                    "INSERT INTO api_football_ticks (match_id, epoch_ms, time_label, market, bookmaker, v1, line, v2, stage) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    inserts,
                )
                conn.commit()
        finally:
            conn.close()

        xq_for_match: Dict[str, Any] = {}
        for kind, mkt in ((0, "ah"), (1, "ou")):
            companies = []
            all_details: Dict[str, List[Dict[str, Any]]] = {}
            for key, b in books.items():
                if not b.get(mkt):
                    continue
                ln, v1, v2 = b[mkt]
                oid = f"af_{mid}_{kind}_{key}"
                ticks = existing.get((mkt, key), [])
                all_details[oid] = ticks
                companies.append(
                    {
                        "company_id": str(b.get("id") or key),
                        "name": b["name"],
                        "is_hkjc": False,
                        "main_odds_id": oid,
                        "lines": [{"odds_id": oid, "live_line": ln, "home": v1, "away": v2}],
                    }
                )
            if companies:
                def_oid = companies[0]["main_odds_id"]
                xq_for_match[f"{kind}_0"] = {
                    "match_id": mid,
                    "oddskind": kind,
                    "is_half": 0,
                    "companies": companies,
                    "default_odds_id": def_oid,
                    "default_ticks": all_details.get(def_oid, []),
                    "all_details": all_details,
                }
        return xq_for_match

    def _fetch_match_deep_detail(self, m: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch lineups, injuries, and H2H for a single fixture."""
        mid = m["id"]
        lineup_obj: Dict[str, Any] = {
            "title": "API-Football 陣容",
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
        injuries_obj: Dict[str, List[Dict[str, Any]]] = {"home": [], "away": []}
        panlu_obj: Dict[str, Any] = {
            "h2h": [],
            "home_recent": [],
            "away_recent": [],
            "home_summary": {"count": 0, "wins": 0, "draws": 0, "losses": 0, "win_rate": 0, "cover_rate": 50, "over_rate": 50, "avg_gf": 0, "avg_ga": 0},
            "away_summary": {"count": 0, "wins": 0, "draws": 0, "losses": 0, "win_rate": 0, "cover_rate": 50, "over_rate": 50, "avg_gf": 0, "avg_ga": 0},
        }

        # 1. Lineups
        try:
            lu_resp = self._get("/fixtures/lineups", {"fixture": mid}).get("response") or []
            for idx, side_lu in enumerate(lu_resp[:2]):
                side_key = "home" if idx == 0 else "away"
                lineup_obj[f"{side_key}_formation"] = side_lu.get("formation") or ""
                lineup_obj[f"{side_key}_coach"] = (side_lu.get("coach") or {}).get("name") or ""
                rows_map: Dict[int, List[Dict[str, Any]]] = {}
                for entry in side_lu.get("startXI") or []:
                    p = entry.get("player") or {}
                    grid = str(p.get("grid") or "1:1")
                    r_idx = int(grid.split(":")[0]) if ":" in grid and grid.split(":")[0].isdigit() else 1
                    rows_map.setdefault(r_idx, []).append(
                        {
                            "number": str(p.get("number") or ""),
                            "name": p.get("name") or "",
                            "full_name": p.get("name") or "",
                            "is_captain": False,
                            "value_wan_eur": 0,
                        }
                    )
                ordered_rows = [rows_map[k] for k in sorted(rows_map.keys())]
                if side_key == "away":
                    ordered_rows.reverse()
                lineup_obj[f"{side_key}_rows"] = ordered_rows
                lineup_obj[f"{side_key}_subs"] = [
                    {
                        "number": str((s.get("player") or {}).get("number") or ""),
                        "name": (s.get("player") or {}).get("name") or "",
                    }
                    for s in (side_lu.get("substitutes") or [])[:12]
                ]
        except Exception:
            pass

        # 2. Injuries
        try:
            inj_resp = self._get("/injuries", {"fixture": mid}).get("response") or []
            for item in inj_resp:
                tid = str((item.get("team") or {}).get("id") or "")
                pl = item.get("player") or {}
                rec = {"number": "", "name": pl.get("name") or "", "reason": pl.get("reason") or "傷停"}
                if tid == m.get("home_team_id"):
                    injuries_obj["home"].append(rec)
                else:
                    injuries_obj["away"].append(rec)
        except Exception:
            pass

        # 3. H2H
        if m.get("home_team_id") and m.get("away_team_id"):
            try:
                h2h_resp = self._get(
                    "/fixtures/headtohead",
                    {"h2h": f"{m['home_team_id']}-{m['away_team_id']}", "last": 8},
                ).get("response") or []
                for fx in h2h_resp:
                    finfo = fx.get("fixture") or {}
                    teams = fx.get("teams") or {}
                    goals = fx.get("goals") or {}
                    lg = fx.get("league") or {}
                    hg, ag = goals.get("home"), goals.get("away")
                    wdl = "和" if hg == ag else ("勝" if (hg or 0) > (ag or 0) else "負")
                    ou_res = "大" if ((hg or 0) + (ag or 0)) >= 3 else "細"
                    panlu_obj["h2h"].append(
                        {
                            "date": str(finfo.get("date") or "")[:10],
                            "league": lg.get("name") or "",
                            "home": (teams.get("home") or {}).get("name") or "",
                            "away": (teams.get("away") or {}).get("name") or "",
                            "score": f"{hg}-{ag}" if hg is not None and ag is not None else "—",
                            "line_cn": "—",
                            "wdl": wdl,
                            "pan_res": "—",
                            "ou_res": ou_res,
                        }
                    )
            except Exception:
                pass

        return {
            "panlu": panlu_obj,
            "lineup": lineup_obj,
            "injuries": injuries_obj,
            "tech_stats": {"rows": []},
            "fetched_at": datetime.datetime.now(HK_TZ).strftime("%H:%M:%S"),
        }

    def export_snapshot(
        self,
        out_path: Optional[str] = None,
        max_odds_pages: int = 6,
        max_detail_matches: int = 12,
    ) -> Tuple[str, Dict[str, Any]]:
        now_hk = datetime.datetime.now(HK_TZ)
        today_ymd = now_hk.strftime("%Y-%m-%d")
        tmrw_hk = now_hk + datetime.timedelta(days=1)
        tmrw_ymd = tmrw_hk.strftime("%Y-%m-%d")
        date_label = f"{now_hk.month}月{now_hk.day}日"

        # Fetch BOTH today and tomorrow (HKT) so tonight's post-midnight European matches (00:00-08:00 HKT) are included!
        fx_today = (self._get("/fixtures", {"date": today_ymd, "timezone": "Asia/Hong_Kong"}).get("response") or [])
        fx_tmrw = (self._get("/fixtures", {"date": tmrw_ymd, "timezone": "Asia/Hong_Kong"}).get("response") or [])
        seen_fx: set[str] = set()
        fx_list = []
        for fx in fx_today + fx_tmrw:
            fid = str((fx.get("fixture") or {}).get("id") or "")
            if fid and fid not in seen_fx:
                seen_fx.add(fid)
                fx_list.append(fx)

        pages_each = max(2, max_odds_pages // 2)
        odds_by_mid = self._fetch_odds_by_date(today_ymd, max_pages=pages_each)
        odds_tmrw = self._fetch_odds_by_date(tmrw_ymd, max_pages=pages_each)
        odds_by_mid.update(odds_tmrw)

        matches: List[Dict[str, Any]] = []
        leagues_map: Dict[str, Dict[str, Any]] = {}
        details_map: Dict[str, Any] = {}
        xinqiu_map: Dict[str, Any] = {}

        for fx in fx_list:
            finfo = fx.get("fixture") or {}
            lg = fx.get("league") or {}
            teams = fx.get("teams") or {}
            goals = fx.get("goals") or {}
            score = fx.get("score") or {}
            ht = score.get("halftime") or {}

            mid = str(finfo.get("id") or "")
            if not mid:
                continue

            lg_id = int(lg.get("id") or 0)
            lg_en = str(lg.get("name") or "League")
            if lg_id in LEAGUE_ZH_MAP:
                lg_hk, lg_cn, lg_color = LEAGUE_ZH_MAP[lg_id]
            elif "a-league women" in lg_en.lower():
                lg_hk, lg_cn, lg_color = ("澳女聯", "澳女联", "#ec4899")
            else:
                lg_hk, lg_cn, lg_color = (lg_en, lg_en, "#0ea5e9")

            kickoff_dt = None
            raw_date = str(finfo.get("date") or "")
            if raw_date:
                try:
                    kickoff_dt = datetime.datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(HK_TZ)
                except ValueError:
                    pass

            st_info = self._map_status(finfo.get("status") or {}, kickoff_dt)
            home_t = teams.get("home") or {}
            away_t = teams.get("away") or {}
            home_en = str(home_t.get("name") or "")
            away_en = str(away_t.get("name") or "")

            books = odds_by_mid.get(mid, {})
            # Pick primary outer bookmaker (Bet365 > Pinnacle > 1xBet > first available)
            primary_bk = None
            for pref in ("bet365", "pinnacle", "1xbet", "williamhill", "marathonbet"):
                if pref in books:
                    primary_bk = books[pref]
                    break
            if primary_bk is None and books:
                primary_bk = next(iter(books.values()))

            ah_line = ah_h = ah_a = None
            ou_line = ou_o = ou_u = None
            eu_live = None
            if primary_bk:
                if primary_bk.get("ah"):
                    ah_line, ah_h, ah_a = primary_bk["ah"]
                if primary_bk.get("ou"):
                    ou_line, ou_o, ou_u = primary_bk["ou"]
                if primary_bk.get("eu"):
                    eu_live = primary_bk["eu"]

            # Record opening -> live ticks & build Xinqiu-compatible split-pane data
            if books:
                xq = self._record_and_load_ticks(mid, books)
                if xq:
                    xinqiu_map[mid] = xq

            odds_obj = {
                "ah": {
                    "open_home": ah_h,
                    "open_line": ah_line,
                    "open_away": ah_a,
                    "live_home": ah_h,
                    "live_line": ah_line,
                    "live_away": ah_a,
                    "run_home": None,
                    "run_line": None,
                    "run_away": None,
                    "open_line_cn": format_handicap_cn(ah_line),
                    "live_line_cn": format_handicap_cn(ah_line),
                    "run_line_cn": "—",
                },
                "ou": {
                    "open_over": ou_o,
                    "open_line": ou_line,
                    "open_under": ou_u,
                    "live_over": ou_o,
                    "live_line": ou_line,
                    "live_under": ou_u,
                    "run_over": None,
                    "run_line": None,
                    "run_under": None,
                    "open_line_cn": format_ou_cn(ou_line),
                    "live_line_cn": format_ou_cn(ou_line),
                },
                "eu": {"open": eu_live, "live": eu_live, "run": None},
            }

            # Build 1X2 bookmakers table for eu_detail
            eu_books = []
            eu_hists: Dict[str, List[Dict[str, Any]]] = {}
            for key, b in books.items():
                if b.get("eu"):
                    e = b["eu"]
                    eu_books.append({"key": key, "name": b["name"], "open": e, "live": e})
                    eu_hists[key] = [
                        {
                            "seq": 1,
                            "time": now_hk.strftime("%m-%d %H:%M"),
                            "stage": "即時",
                            "home": e[0],
                            "draw": e[1],
                            "away": e[2],
                        }
                    ]

            m_obj: Dict[str, Any] = {
                "id": mid,
                "league_color": lg_color,
                "league_cn": lg_cn,
                "league_hk": lg_hk,
                "league_en": lg_en,
                "home_cn": home_en,
                "home_hk": home_en,
                "home_en": home_en,
                "away_cn": away_en,
                "away_hk": away_en,
                "away_en": away_en,
                "home_team_id": str(home_t.get("id") or ""),
                "away_team_id": str(away_t.get("id") or ""),
                "date_md": kickoff_dt.strftime("%m-%d") if kickoff_dt else today_ymd[5:],
                "year": str(kickoff_dt.year if kickoff_dt else now_hk.year),
                "kickoff": st_info["kickoff_hm"],
                "kickoff_iso": st_info["kickoff_iso"],
                "status": st_info,
                "home_score": goals.get("home") if st_info["group"] != "upcoming" else None,
                "away_score": goals.get("away") if st_info["group"] != "upcoming" else None,
                "ht_score": f"{ht.get('home')}-{ht.get('away')}" if ht.get("home") is not None else "",
                "home_red": 0,
                "away_red": 0,
                "home_yellow": 0,
                "away_yellow": 0,
                "home_rank": "",
                "away_rank": "",
                "home_corner": None,
                "away_corner": None,
                "odds": odds_obj,
                "is_hkjc": lg_id in FOCUS_LEAGUE_IDS,
                "hkjc_code": f"AF{mid[-4:]}" if lg_id in FOCUS_LEAGUE_IDS else "",
                "hkjc": None,
                "hkjc_tags": ["focus"] if lg_id in FOCUS_LEAGUE_IDS else [],
                "corners_odds": None,
            }

            m_obj["prediction"] = compute_prediction(m_obj, None)
            matches.append(m_obj)

            if eu_books:
                details_map[mid] = {
                    "eu_detail": {"bookmakers": eu_books, "histories": eu_hists},
                    "prediction": m_obj["prediction"],
                    "fetched_at": now_hk.strftime("%H:%M:%S"),
                }

            if lg_hk not in leagues_map:
                leagues_map[lg_hk] = {
                    "name": lg_hk,
                    "name_cn": lg_cn,
                    "color": lg_color,
                    "count": 0,
                    "hkjc_count": 0,
                }
            leagues_map[lg_hk]["count"] += 1
            if m_obj["is_hkjc"]:
                leagues_map[lg_hk]["hkjc_count"] += 1

        # Fetch deep lineups / injuries / H2H for top priority matches (quota-friendly)
        prio_matches = sorted(
            matches,
            key=lambda x: (
                0 if x["status"]["group"] == "live" else (1 if x["status"]["group"] == "upcoming" else 2),
                0 if x["is_hkjc"] else 1,
                x["status"]["kickoff_epoch"] or 9999999999,
            ),
        )
        for m in prio_matches[:max_detail_matches]:
            deep = self._fetch_match_deep_detail(m)
            base_det = details_map.get(m["id"], {})
            base_det.update(deep)
            m["prediction"] = compute_prediction(m, base_det)
            base_det["prediction"] = m["prediction"]
            details_map[m["id"]] = base_det

        hkjc_items = [m for m in matches if m["is_hkjc"]]
        overview = {
            "date_label": date_label,
            "updated_at": f"API-Football · {now_hk.strftime('%Y-%m-%d %H:%M:%S HKT')}",
            "sync_count": 1,
            "provider": "api_football",
            "requests_used": self.requests_used,
            "counts": {
                "total_outer": len(matches),
                "hkjc_total": len(hkjc_items),
                "live": sum(1 for m in matches if m["status"]["group"] == "live"),
                "upcoming": sum(1 for m in matches if m["status"]["group"] == "upcoming"),
                "hkjc_focus": len(hkjc_items),
                "hkjc_elite": sum(1 for m in hkjc_items if (m["prediction"].get("confidence") or 0) >= 72),
                "hkjc_sharp": 0,
                "hkjc_goals": sum(1 for m in hkjc_items if (m["prediction"].get("xg_total") or 0) >= 2.7),
                "hkjc_live_soon": sum(1 for m in hkjc_items if m["status"]["group"] in ("live", "upcoming")),
            },
            "leagues": sorted(leagues_map.values(), key=lambda x: (-x["hkjc_count"], -x["count"])),
            "recent_changes": [],
            "matches": matches,
        }

        snap = {"overview": overview, "details": details_map, "xinqiu": xinqiu_map}
        target_path = out_path or os.path.join(ROOT_DIR, "live_snapshot.js")
        with open(target_path, "w", encoding="utf-8") as f:
            f.write("window.__YUCE_SNAPSHOT__ = ")
            json.dump(snap, f, ensure_ascii=False, separators=(",", ":"))
            f.write(";\n")
        return target_path, overview
