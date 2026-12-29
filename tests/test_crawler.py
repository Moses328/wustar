"""Automated unit tests for Yuce's modular crawler, anti-leakage SQLite storage, and parsers."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import httpx
import pytest

from crawler import (
    HK_TZ,
    MatchRecord,
    OddsSnapshot,
    ScraperConfig,
    SQLiteStorage,
    TitanFetcher,
    build_hkjc_snapshot,
    decode_response_bytes,
    parse_archive_html_matches,
    parse_bfdata_matches,
    parse_goal_xml_odds,
)


def test_decode_response_bytes_utf8_bom_and_gb18030() -> None:
    bom_payload = "\ufeff粵語繁體測試".encode("utf-8-sig")
    assert decode_response_bytes(bom_payload, "application/javascript") == "粵語繁體測試"

    gb_payload = "球探完场比分-阿联酋超".encode("gb18030")
    assert decode_response_bytes(gb_payload, "text/html; charset=gb2312") == "球探完场比分-阿联酋超"
    assert decode_response_bytes(gb_payload, "") == "球探完场比分-阿联酋超"


def test_fetcher_exponential_backoff_and_polite_delay() -> None:
    calls: list[int] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "3.2"}, text="Too Many Requests")
        if len(calls) == 2:
            return httpx.Response(403, text="Forbidden")
        return httpx.Response(200, text="ok_payload")

    cfg = ScraperConfig(
        polite_delay_enabled=True,
        min_delay_seconds=1.5,
        max_delay_seconds=4.0,
        max_retries=3,
        backoff_base_seconds=2.0,
    )
    transport = httpx.MockTransport(handler)
    with TitanFetcher(cfg, transport=transport, sleep_fn=sleeps.append) as fetcher:
        res1 = fetcher.get_text("https://livestatic.titan007.com/test1")
        res2 = fetcher.get_text("https://livestatic.titan007.com/test2")

    assert res1 == "ok_payload"
    assert res2 == "ok_payload"
    assert len(calls) == 4
    assert len(sleeps) == 3
    assert sleeps[0] == pytest.approx(3.2)
    assert 4.25 <= sleeps[1] <= 5.15
    assert 1.5 <= sleeps[2] <= 4.0


def test_parse_bfdata_matches_strips_html_and_normalizes_scores() -> None:
    def make_row(
        idx: int,
        mid: str,
        lg_cn: str,
        lg_hk: str,
        h_cn: str,
        h_hk: str,
        a_cn: str,
        a_hk: str,
        hm: str,
        state: str,
        hs: str,
        as_: str,
        hts: str,
        ats: str,
        md: str,
        yr: str,
    ) -> str:
        arr = [""] * 50
        arr[0] = mid
        arr[2] = lg_cn
        arr[3] = lg_hk
        arr[5] = h_cn
        arr[6] = h_hk
        arr[8] = a_cn
        arr[9] = a_hk
        arr[11] = hm
        arr[12] = "2026,11,29,23,45,00"
        arr[13] = state
        arr[14] = hs
        arr[15] = as_
        arr[16] = hts
        arr[17] = ats
        arr[36] = md
        arr[43] = yr
        return f'A[{idx}]="{"^".join(arr)}".split(\'^\');'

    payload = "\n".join(
        [
            make_row(
                1,
                "3127499",
                "孟加拉杯",
                "孟加拉盃",
                "巴斯顺达拉国王",
                "巴斯順達拉國王<font color=#880000>(中)</font>",
                "PWD体育",
                "PWD體育",
                "16:30",
                "-1",
                "2",
                "0",
                "1",
                "0",
                "12-29",
                "2026",
            ),
            make_row(
                2,
                "3101699",
                "阿联酋超",
                "阿聯酋超",
                "艾因",
                "艾阿恩",
                "阿治曼",
                "阿積曼",
                "23:45",
                "0",
                "0",
                "0",
                "",
                "",
                "12-29",
                "2026",
            ),
        ]
    )

    records = parse_bfdata_matches(payload, prefer_traditional=True)
    assert len(records) == 2
    assert records[0].home_team == "巴斯順達拉國王(中)"
    assert records[0].status == "FT"
    assert records[0].ft_score == "2-0"
    assert records[0].ht_score == "1-0"
    assert records[0].kickoff_time == "2026-12-29 16:30:00+08:00"
    assert records[1].status == "SCHEDULED"
    assert records[1].ft_score == "-"
    assert records[1].ht_score == "-"


def test_anti_leakage_hkjc_and_deduplication_in_sqlite(tmp_path: Path) -> None:
    db_file = tmp_path / "test_yuce.db"
    storage = SQLiteStorage(db_file)

    ft_match = MatchRecord(
        match_id="1001",
        league="澳超",
        kickoff_time="2026-12-29 16:45:00+08:00",
        home_team="墨爾本勝利",
        away_team="威靈頓鳳凰",
        status="FT",
        ht_score="0-2",
        ft_score="1-2",
    )
    sched_match = MatchRecord(
        match_id="1002",
        league="阿聯酋超",
        kickoff_time="2026-12-29 23:45:00+08:00",
        home_team="艾阿恩",
        away_team="阿積曼",
        status="SCHEDULED",
        ht_score="-",
        ft_score="-",
    )

    s1 = storage.upsert_matches([ft_match, sched_match])
    assert s1.inserted == 2

    # Settled FT match must never be overwritten
    tampered_ft = MatchRecord(
        match_id="1001",
        league="澳超",
        kickoff_time="2026-12-29 16:45:00+08:00",
        home_team="墨爾本勝利",
        away_team="威靈頓鳳凰",
        status="FT",
        ht_score="9-9",
        ft_score="9-9",
    )
    s2 = storage.upsert_matches([tampered_ft, sched_match])
    assert s2.skipped_settled == 1
    assert s2.skipped_unchanged == 1

    xml = (
        "<?xml version='1.0' encoding='UTF-8'?><c><match>"
        "<m>1001,111,0.25,0.96,0.82,222,2.16,3.27,2.78,333,2.75,0.92,0.80,1,0,0,0,3,3</m>"
        "<m>1002,112,1.5,0.83,0.98,223,1.30,5.00,7.00,334,3.25,0.85,0.95,1,0,0,0,2,2</m>"
        "</match></c>"
    )
    t0 = datetime(2026, 12, 29, 22, 0, 0, tzinfo=HK_TZ)
    snaps = parse_goal_xml_odds(
        xml_payload=xml,
        bookmaker="Crown",
        matches_by_id={"1001": ft_match, "1002": sched_match},
        recorded_at=t0,
        include_inplay=False,
    )
    hk_snap = build_hkjc_snapshot(sched_match, {"live": [1.22, 5.10, 7.80]}, t0)
    assert hk_snap is not None
    assert build_hkjc_snapshot(ft_match, {"live": [2.05, 3.30, 2.95]}, t0) is None

    o1 = storage.insert_odds_snapshots([*snaps, hk_snap], min_interval_seconds=1800)
    assert o1.inserted_new == 4

    # Direct post-kickoff snapshot blocked by storage leakage guard
    leaked = OddsSnapshot(
        match_id="1001",
        bookmaker="Bet365",
        market_type="1X2",
        line="-",
        home_or_over_odds=2.16,
        draw_odds=3.27,
        away_or_under_odds=2.78,
        recorded_at="2026-12-29 22:00:00+08:00",
    )
    assert storage.insert_odds_snapshots([leaked]).skipped_leakage_guard == 1

    # Unchanged within interval -> skipped
    t1 = datetime(2026, 12, 29, 22, 5, 0, tzinfo=HK_TZ)
    snaps_unchanged = parse_goal_xml_odds(xml, "Crown", {"1002": sched_match}, t1)
    assert storage.insert_odds_snapshots(snaps_unchanged, min_interval_seconds=1800).skipped_duplicate == 3

    # Changed value -> inserted
    xml_changed = xml.replace("1.30,5.00,7.00", "1.26,5.10,7.20")
    t2 = datetime(2026, 12, 29, 22, 10, 0, tzinfo=HK_TZ)
    snaps_changed = parse_goal_xml_odds(xml_changed, "Crown", {"1002": sched_match}, t2)
    o3 = storage.insert_odds_snapshots(snaps_changed, min_interval_seconds=1800)
    assert o3.inserted_changed == 1
    assert o3.skipped_duplicate == 2


def test_parse_archive_html_matches() -> None:
    sample_html = """
    <tr height=18 align=center id='tr1_1' sId='3133264'>
      <td><span>印展联U21</span></td>
      <td>28日12:30</td>
      <td>完</td>
      <td><span name='red'><img src='x.gif'></span> 联盟队U21</td>
      <td><font color=blue>1</font>-<font color=red>5</font></td>
      <td>旁遮普U21</td>
      <td><font color=blue>0</font>-<font color=red>3</font></td>
    </tr>
    """
    res = parse_archive_html_matches(sample_html, "20261228")
    assert len(res) == 1
    assert res[0].match_id == "3133264"
    assert res[0].status == "FT"
    assert res[0].ft_score == "1-5"
    assert res[0].ht_score == "0-3"
