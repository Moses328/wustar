"""Pure parsing functions for Titan007 match feeds, multi-bookmaker XML odds, HKJC odds, and HTML archives."""

from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

from .config import HK_TZ, INPLAY_STATUSES, MATCH_STATE_MAP
from .models import MatchRecord, OddsSnapshot

logger = logging.getLogger(__name__)

_BFDATA_ROW_RE = re.compile(r'^A\[\d+\]\s*=\s*"(.*)"\.split\(\'\^\'\);?$')
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_ARCHIVE_TR_RE = re.compile(
    r"<tr[^>]*\bsId=['\"]?(?P<sid>\d+)['\"]?[^>]*>(?P<body>.*?)</tr>",
    flags=re.IGNORECASE | re.DOTALL,
)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", flags=re.IGNORECASE | re.DOTALL)


def clean_text(raw: str) -> str:
    """Strip inline HTML tags (such as `<font color=#880000>(中)</font>`), unescape entities, and trim."""
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    no_tags = _HTML_TAG_RE.sub("", unescaped)
    return _WHITESPACE_RE.sub(" ", no_tags).strip()


def format_hk_datetime(dt: datetime) -> str:
    """Format an aware datetime in Hong Kong / Beijing time (`+08:00`) as ISO-8601."""
    return dt.astimezone(HK_TZ).isoformat(sep=" ", timespec="seconds")


def parse_kickoff_iso(
    time_hm: str,
    date_md: str,
    year_str: str,
    fallback_js_tuple: str = "",
) -> str:
    """
    Build `YYYY-MM-DD HH:MM:SS+08:00` from `A[11]` (`HH:MM`), `A[36]` (`MM-DD`), and `A[43]` (`YYYY`).
    Falls back to `A[12]` (`YYYY,MM_zero_based,DD,HH,MM,SS`) if needed.
    """
    try:
        year = int(year_str.strip())
        month_s, day_s = date_md.strip().split("-")
        hour_s, min_s = time_hm.strip().split(":")
        dt = datetime(year, int(month_s), int(day_s), int(hour_s), int(min_s), 0, tzinfo=HK_TZ)
        return format_hk_datetime(dt)
    except (ValueError, AttributeError):
        parts = [p.strip() for p in fallback_js_tuple.split(",")]
        if len(parts) >= 6:
            dt = datetime(
                int(parts[0]),
                int(parts[1]) + 1,
                int(parts[2]),
                int(parts[3]),
                int(parts[4]),
                int(parts[5]),
                tzinfo=HK_TZ,
            )
            return format_hk_datetime(dt)
        now_hk = datetime.now(tz=HK_TZ)
        return format_hk_datetime(now_hk)


def _format_score(home_raw: str, away_raw: str) -> str:
    h = home_raw.strip()
    a = away_raw.strip()
    if h.lstrip("-").isdigit() and a.lstrip("-").isdigit():
        return f"{int(h)}-{int(a)}"
    return "-"


def parse_bfdata_matches(js_payload: str, prefer_traditional: bool = True) -> list[MatchRecord]:
    """Parse `bfdata_ut.js` into normalized `MatchRecord` entries."""
    records: list[MatchRecord] = []
    seen_ids: set[str] = set()

    for raw_line in js_payload.replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line.startswith("A["):
            continue
        m = _BFDATA_ROW_RE.match(line)
        if not m:
            continue

        fields = m.group(1).split("^")
        if len(fields) < 44:
            continue

        match_id = fields[0].strip()
        if not match_id or match_id == "0" or match_id in seen_ids:
            continue

        league = clean_text(
            (fields[3] or fields[2]) if prefer_traditional else (fields[2] or fields[3])
        )
        home_team = clean_text(
            (fields[6] or fields[5]) if prefer_traditional else (fields[5] or fields[6])
        )
        away_team = clean_text(
            (fields[9] or fields[8]) if prefer_traditional else (fields[8] or fields[9])
        )
        if not (league and home_team and away_team):
            continue

        try:
            state_code = int(fields[13].strip())
        except ValueError:
            continue

        status = MATCH_STATE_MAP.get(state_code, f"UNKNOWN_{state_code}")
        kickoff_time = parse_kickoff_iso(fields[11], fields[36], fields[43], fields[12])

        if status in {"SCHEDULED", "POSTPONED", "TBD", "CANCELLED"}:
            ft_score = "-"
            ht_score = "-"
        elif status == "1H":
            ft_score = _format_score(fields[14], fields[15])
            ht_score = "-"
        else:
            ft_score = _format_score(fields[14], fields[15])
            ht_score = _format_score(fields[16], fields[17])

        seen_ids.add(match_id)
        records.append(
            MatchRecord(
                match_id=match_id,
                league=league,
                kickoff_time=kickoff_time,
                home_team=home_team,
                away_team=away_team,
                status=status,
                ht_score=ht_score,
                ft_score=ft_score,
            )
        )

    return records


def normalize_line_str(raw_line: str) -> str:
    """Normalize numeric handicap / total line strings consistently ('2.50' -> '2.5', '-0.0' -> '0')."""
    text = raw_line.strip()
    if not text:
        return ""
    try:
        val = float(text)
    except ValueError:
        return text
    if val == 0.0:
        return "0"
    return f"{val:.4f}".rstrip("0").rstrip(".")


def _safe_positive_float(raw: str) -> float | None:
    text = raw.strip()
    if not text:
        return None
    try:
        val = float(text)
    except ValueError:
        return None
    return val if val > 0.0 else None


def parse_goal_xml_odds(
    xml_payload: str,
    bookmaker: str,
    matches_by_id: dict[str, MatchRecord],
    recorded_at: datetime,
    include_inplay: bool = False,
) -> list[OddsSnapshot]:
    """
    Parse Titan007 `goal{companyID}.xml` / `goalBf3.xml` into `OddsSnapshot` records
    while strictly preventing future data leakage.
    """
    cleaned_xml = xml_payload.lstrip("\ufeff").strip()
    if not cleaned_xml:
        return []

    root = ET.fromstring(cleaned_xml)
    match_container = root.find("match")
    if match_container is None:
        return []

    recorded_iso = format_hk_datetime(recorded_at)
    recorded_hk = recorded_at.astimezone(HK_TZ)
    snapshots: list[OddsSnapshot] = []

    for m_el in match_container.findall("m"):
        raw_csv = (m_el.text or "").strip()
        if not raw_csv:
            continue

        d = raw_csv.split(",")
        if len(d) < 17:
            continue

        match_id = d[0].strip()
        match = matches_by_id.get(match_id)
        if match is None:
            continue

        kickoff_dt = datetime.fromisoformat(match.kickoff_time)
        zoudi_flag = d[13].strip()
        stage_flag = d[17].strip() if len(d) > 17 else ""
        is_running_odds = zoudi_flag == "2" or stage_flag == "3"

        if match.status == "SCHEDULED" and recorded_hk < kickoff_dt and not is_running_odds:
            market_suffix = ""
        elif include_inplay and match.status in INPLAY_STATUSES:
            market_suffix = "_INPLAY"
        else:
            continue

        # 1. Asian Handicap (亞盤): line=D[2], home=D[3], away=D[4], closed_flag=D[14]
        ah_closed = d[14].strip() != "0"
        ah_line = normalize_line_str(d[2])
        ah_home = _safe_positive_float(d[3])
        ah_away = _safe_positive_float(d[4])
        if not ah_closed and ah_line and ah_home is not None and ah_away is not None:
            snapshots.append(
                OddsSnapshot(
                    match_id=match_id,
                    bookmaker=bookmaker,
                    market_type=f"AH{market_suffix}",
                    line=ah_line,
                    home_or_over_odds=ah_home,
                    draw_odds=None,
                    away_or_under_odds=ah_away,
                    recorded_at=recorded_iso,
                )
            )

        # 2. European 1X2 (歐賠): home=D[6], draw=D[7], away=D[8], closed_flag=D[15]
        ou1x2_closed = d[15].strip() != "0"
        e_home = _safe_positive_float(d[6])
        e_draw = _safe_positive_float(d[7])
        e_away = _safe_positive_float(d[8])
        if not ou1x2_closed and e_home is not None and e_draw is not None and e_away is not None:
            snapshots.append(
                OddsSnapshot(
                    match_id=match_id,
                    bookmaker=bookmaker,
                    market_type=f"1X2{market_suffix}",
                    line="-",
                    home_or_over_odds=e_home,
                    draw_odds=e_draw,
                    away_or_under_odds=e_away,
                    recorded_at=recorded_iso,
                )
            )

        # 3. Over/Under (大小球): line=D[10], over=D[11], under=D[12], closed_flag=D[16]
        total_closed = d[16].strip() != "0"
        ou_line = normalize_line_str(d[10])
        ou_over = _safe_positive_float(d[11])
        ou_under = _safe_positive_float(d[12])
        if not total_closed and ou_line and ou_over is not None and ou_under is not None:
            snapshots.append(
                OddsSnapshot(
                    match_id=match_id,
                    bookmaker=bookmaker,
                    market_type=f"OU{market_suffix}",
                    line=ou_line,
                    home_or_over_odds=ou_over,
                    draw_odds=None,
                    away_or_under_odds=ou_under,
                    recorded_at=recorded_iso,
                )
            )

    return snapshots


def build_hkjc_snapshot(
    match: MatchRecord,
    hkjc_info: dict[str, Any] | None,
    recorded_at: datetime,
) -> OddsSnapshot | None:
    """Build a strict pre-match `HKJC` `1X2` snapshot when `status == 'SCHEDULED'` and pre-kickoff."""
    if not hkjc_info or match.status != "SCHEDULED":
        return None
    recorded_hk = recorded_at.astimezone(HK_TZ)
    if recorded_hk >= datetime.fromisoformat(match.kickoff_time):
        return None
    live_arr = hkjc_info.get("live") or hkjc_info.get("open") or []
    if len(live_arr) < 3 or not all(isinstance(v, (int, float)) and v > 1.0 for v in live_arr[:3]):
        return None
    return OddsSnapshot(
        match_id=match.match_id,
        bookmaker="HKJC",
        market_type="1X2",
        line="-",
        home_or_over_odds=float(live_arr[0]),
        draw_odds=float(live_arr[1]),
        away_or_under_odds=float(live_arr[2]),
        recorded_at=format_hk_datetime(recorded_at),
    )


def parse_archive_html_matches(html_payload: str, yyyymmdd: str) -> list[MatchRecord]:
    """Parse historical finished matches from `bf.titan007.com/football/Over_YYYYMMDD.htm`."""
    if len(yyyymmdd) != 8 or not yyyymmdd.isdigit():
        raise ValueError(f"Expected 8-digit YYYYMMDD date string, got {yyyymmdd!r}")

    base_year = int(yyyymmdd[:4])
    base_month = int(yyyymmdd[4:6])
    records: list[MatchRecord] = []
    seen_ids: set[str] = set()

    for tr_match in _ARCHIVE_TR_RE.finditer(html_payload):
        match_id = tr_match.group("sid").strip()
        if not match_id or match_id in seen_ids:
            continue

        tds = [clean_text(td) for td in _TD_RE.findall(tr_match.group("body"))]
        if len(tds) < 7:
            continue

        league, raw_time, raw_status, home_team, raw_ft, away_team, raw_ht = tds[:7]
        if not (league and home_team and away_team):
            continue

        kickoff_iso: str | None = None
        m_day = re.match(r"^(\d{1,2})日(\d{1,2}):(\d{2})$", raw_time)
        if m_day:
            day_num = int(m_day.group(1))
            hour_num = int(m_day.group(2))
            min_num = int(m_day.group(3))
            month_num = base_month
            year_num = base_year
            if base_month == 12 and day_num == 1 and int(yyyymmdd[6:8]) >= 28:
                month_num = 1
                year_num = base_year + 1
            elif day_num == 1 and int(yyyymmdd[6:8]) >= 28:
                month_num = base_month + 1
            elif int(yyyymmdd[6:8]) == 1 and day_num >= 28:
                if base_month == 1:
                    month_num = 12
                    year_num = base_year - 1
                else:
                    month_num = base_month - 1
            dt = datetime(year_num, month_num, day_num, hour_num, min_num, 0, tzinfo=HK_TZ)
            kickoff_iso = format_hk_datetime(dt)
        else:
            m_md = re.match(r"^(?:(\d{4})-)?(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})$", raw_time)
            if m_md:
                yr = int(m_md.group(1)) if m_md.group(1) else base_year
                dt = datetime(
                    yr,
                    int(m_md.group(2)),
                    int(m_md.group(3)),
                    int(m_md.group(4)),
                    int(m_md.group(5)),
                    0,
                    tzinfo=HK_TZ,
                )
                kickoff_iso = format_hk_datetime(dt)

        if kickoff_iso is None:
            continue

        status_map = {
            "完": "FT",
            "未": "SCHEDULED",
            "推迟": "POSTPONED",
            "推遲": "POSTPONED",
            "取消": "CANCELLED",
            "腰斩": "ABANDONED",
            "腰斬": "ABANDONED",
            "中断": "INTERRUPTED",
            "中斷": "INTERRUPTED",
            "待定": "TBD",
        }
        status = status_map.get(raw_status, "SCHEDULED" if raw_ft in {"", "-", "VS"} else "FT")

        ft_parts = raw_ft.split("-") if "-" in raw_ft else []
        ht_parts = raw_ht.split("-") if "-" in raw_ht else []
        ft_score = _format_score(ft_parts[0], ft_parts[1]) if len(ft_parts) == 2 else "-"
        ht_score = _format_score(ht_parts[0], ht_parts[1]) if len(ht_parts) == 2 else "-"

        seen_ids.add(match_id)
        records.append(
            MatchRecord(
                match_id=match_id,
                league=league,
                kickoff_time=kickoff_iso,
                home_team=home_team,
                away_team=away_team,
                status=status,
                ht_score=ht_score,
                ft_score=ft_score,
            )
        )

    return records
