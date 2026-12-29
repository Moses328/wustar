#!/usr/bin/env python3
"""
Quantitative Football Prediction Engine (predictor.py)
Combines scraped Titan007 opening-to-live water movements, multi-bookmaker & HKJC
de-vigged probabilities, Poisson expected goals (xG), recent Asian Handicap cover
rates, lineup market values, and injury/suspension penalties.
"""

import math
from typing import Any, Dict, List, Optional, Tuple


HANDICAP_CN = {
    0.0: "平手",
    0.25: "平/半",
    0.5: "半球",
    0.75: "半/一",
    1.0: "一球",
    1.25: "一/球半",
    1.5: "球半",
    1.75: "球半/兩",
    2.0: "兩球",
    2.25: "兩/兩半",
    2.5: "兩球半",
    2.75: "兩半/三",
    3.0: "三球",
    3.25: "三/三半",
    3.5: "三球半",
}


def format_handicap_cn(line: Optional[float]) -> str:
    """Format Titan007 Asian Handicap line (positive = Home gives handicap)."""
    if line is None:
        return "未開盤"
    try:
        val = float(line)
    except (TypeError, ValueError):
        return str(line)
    if abs(val) < 1e-6:
        return "平手 (0)"
    abs_v = round(abs(val) * 4) / 4.0
    label = HANDICAP_CN.get(abs_v, f"{abs_v:g}球")
    prefix = "主讓" if val > 0 else "受讓"
    sign_num = f"-{abs_v:g}" if val > 0 else f"+{abs_v:g}"
    return f"{prefix}{label} ({sign_num})"


def format_ou_cn(line: Optional[float]) -> str:
    if line is None:
        return "—"
    try:
        val = float(line)
    except (TypeError, ValueError):
        return str(line)
    frac = round((val % 1) * 4) / 4.0
    whole = int(math.floor(val))
    if abs(frac - 0.25) < 1e-4:
        return f"{whole}/{whole + 0.5:g} 球"
    if abs(frac - 0.75) < 1e-4:
        return f"{whole + 0.5:g}/{whole + 1} 球"
    return f"{val:g} 球"


def devig_1x2(h: float, d: float, a: float) -> Tuple[float, float, float, float]:
    """Return vig-free (p_home, p_draw, p_away, payout_rate) using power de-vigging."""
    if not (h and d and a) or min(h, d, a) <= 1.0:
        return (0.42, 0.27, 0.31, 0.92)
    inv_h, inv_d, inv_a = 1.0 / h, 1.0 / d, 1.0 / a
    overround = inv_h + inv_d + inv_a
    payout = 1.0 / overround if overround > 0 else 0.92
    # Power method slightly penalizes longshot bias better than proportional
    k = 1.0
    if overround > 1.001:
        # 2-step Newton approximation for h^(-k) + d^(-k) + a^(-k) = 1
        for _ in range(3):
            f = (inv_h ** k) + (inv_d ** k) + (inv_a ** k) - 1.0
            df = (
                (inv_h ** k) * math.log(max(inv_h, 1e-6))
                + (inv_d ** k) * math.log(max(inv_d, 1e-6))
                + (inv_a ** k) * math.log(max(inv_a, 1e-6))
            )
            if abs(df) > 1e-6:
                k -= f / df
        k = max(0.85, min(1.35, k))
    ph, pd, pa = inv_h ** k, inv_d ** k, inv_a ** k
    s = ph + pd + pa
    return (ph / s, pd / s, pa / s, payout)


def poisson_pmf(k: int, lam: float) -> float:
    lam = max(0.15, min(4.8, lam))
    return (lam ** k) * math.exp(-lam) / math.factorial(k)


def solve_lambdas_from_market(
    p_home: float,
    p_draw: float,
    p_away: float,
    ou_line: Optional[float],
    ou_over_water: Optional[float],
    ou_under_water: Optional[float],
    ah_line: Optional[float],
    ah_home_water: Optional[float],
    ah_away_water: Optional[float],
) -> Tuple[float, float]:
    """Derive expected goals (lambda_home, lambda_away) coherent with O/U & AH lines."""
    total_xg = 2.55
    if ou_line and ou_line > 0.5:
        total_xg = float(ou_line)
        if ou_over_water and ou_under_water:
            # Lower over water => market expects slightly more goals than line
            water_diff = float(ou_under_water) - float(ou_over_water)
            total_xg += water_diff * 0.42
    total_xg = max(1.45, min(4.45, total_xg))

    if ah_line is not None:
        # Titan007 convention: positive ah_line = Home gives handicap (Home stronger)
        supremacy = float(ah_line)
        if ah_home_water and ah_away_water:
            supremacy += (float(ah_away_water) - float(ah_home_water)) * 0.35
    else:
        supremacy = (p_home - p_away) * 1.65

    lam_h = max(0.32, (total_xg + supremacy) / 2.0)
    lam_a = max(0.28, (total_xg - supremacy) / 2.0)
    return (round(lam_h, 2), round(lam_a, 2))


def compute_prediction(match: Dict[str, Any], detail: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Compute comprehensive 6-factor quantitative prediction for a match.
    Works both on fast bulk match data and enriched deep-detail data.
    """
    odds = match.get("odds", {})
    ah = odds.get("ah", {})
    eu = odds.get("eu", {})
    ou = odds.get("ou", {})
    hkjc = match.get("hkjc") or {}
    books = match.get("bookmakers") or {}

    # 1. Base Vig-Free 1X2 Probabilities (prefer Crown/Bet365/sbOdds consensus)
    eu_live = eu.get("live") or eu.get("open") or []
    b365_eu = (books.get("bet365") or {}).get("eu_live") or []
    crown_eu = (books.get("crown") or {}).get("eu_live") or []
    macau_eu = (books.get("macauslot") or {}).get("eu_live") or []
    hkjc_eu = hkjc.get("live") or hkjc.get("open") or []

    samples = []
    for arr, weight in ((crown_eu, 1.25), (b365_eu, 1.2), (eu_live, 1.0), (macau_eu, 1.15), (hkjc_eu, 0.95)):
        if len(arr) >= 3 and all(x and x > 1.0 for x in arr[:3]):
            ph, pd, pa, _ = devig_1x2(arr[0], arr[1], arr[2])
            samples.append((ph, pd, pa, weight))

    if samples:
        tw = sum(w for *_, w in samples)
        p_home = sum(x[0] * x[3] for x in samples) / tw
        p_draw = sum(x[1] * x[3] for x in samples) / tw
        p_away = sum(x[2] * x[3] for x in samples) / tw
    else:
        # Derive from Asian Handicap if 1X2 missing
        line = ah.get("live_line") if ah.get("live_line") is not None else (ah.get("open_line") or 0.0)
        p_home = min(0.78, max(0.16, 0.44 + float(line) * 0.17))
        p_draw = max(0.16, 0.28 - abs(float(line)) * 0.04)
        p_away = max(0.08, 1.0 - p_home - p_draw)

    # 2. Opening -> Live Water-Level & Line Drift Signal (初盤 -> 即時水位異動)
    ah_open_line = ah.get("open_line")
    ah_live_line = ah.get("live_line")
    ah_open_h = ah.get("open_home")
    ah_live_h = ah.get("live_home")
    ah_open_a = ah.get("open_away")
    ah_live_a = ah.get("live_away")

    drift_score_home = 0.0  # positive favors Home, negative favors Away
    signals: List[str] = []

    if ah_open_line is not None and ah_live_line is not None:
        line_delta = float(ah_live_line) - float(ah_open_line)
        if abs(line_delta) >= 0.25:
            drift_score_home += line_delta * 0.14
            if line_delta > 0:
                signals.append(f"亞盤升盤（{format_handicap_cn(ah_open_line)} → {format_handicap_cn(ah_live_line)}），主隊讓步力度增強")
            else:
                signals.append(f"亞盤退盤（{format_handicap_cn(ah_open_line)} → {format_handicap_cn(ah_live_line)}），客隊下盤支撐明顯")

    if ah_open_h is not None and ah_live_h is not None:
        water_delta_h = float(ah_live_h) - float(ah_open_h)
        # Only pure water drop on stable/rising line favors that side
        if (ah_open_line == ah_live_line) and abs(water_delta_h) >= 0.03:
            drift_score_home += (-water_delta_h) * 0.22
            if water_delta_h < 0:
                signals.append(f"主隊水位持續下調（初盤 {ah_open_h:.2f} → 即時 {ah_live_h:.2f} ↓），資金流向主勝上盤")
            else:
                signals.append(f"客隊水位持續走低（初盤 {ah_open_a or 0:.2f} → 即時 {ah_live_a or 0:.2f} ↓），外圍防範客隊取分")

    # 3. HKJC vs Outer-Market Divergence (馬會 vs 外圍折算差價)
    hkjc_edge = None
    if len(hkjc_eu) >= 3 and all(x and x > 1.0 for x in hkjc_eu[:3]):
        h_ph, h_pd, h_pa, h_ret = devig_1x2(hkjc_eu[0], hkjc_eu[1], hkjc_eu[2])
        diff_h = h_ph - p_home
        diff_a = h_pa - p_away
        hkjc_edge = {
            "home_odds": hkjc_eu[0],
            "draw_odds": hkjc_eu[1],
            "away_odds": hkjc_eu[2],
            "return_rate": round(h_ret * 100, 1),
            "home_guard_pct": round(diff_h * 100, 1),
            "away_guard_pct": round(diff_a * 100, 1),
        }
        if diff_h >= 0.022:
            drift_score_home += 0.025
            signals.append(f"香港馬會主勝賠率 ({hkjc_eu[0]:.2f}) 防守比外圍均值更深 (+{diff_h*100:.1f}% 隱含勝率)")
        elif diff_a >= 0.022:
            drift_score_home -= 0.025
            signals.append(f"香港馬會客勝賠率 ({hkjc_eu[2]:.2f}) 明顯壓低 (+{diff_a*100:.1f}% 防範客冷)")

    # 4. Enriched Scraped Factors (H2H/Recent Panlu, Lineup Market Value, Injuries, Tech Stats)
    form_adj = 0.0
    squad_adj = 0.0
    xg_home_adj = 0.0
    xg_away_adj = 0.0

    if detail:
        panlu = detail.get("panlu") or {}
        h_rec = panlu.get("home_summary") or {}
        a_rec = panlu.get("away_summary") or {}
        if h_rec.get("count") and a_rec.get("count"):
            cover_diff = (h_rec.get("cover_rate", 50) - a_rec.get("cover_rate", 50)) / 100.0
            win_diff = (h_rec.get("win_rate", 50) - a_rec.get("win_rate", 50)) / 100.0
            form_adj = cover_diff * 0.035 + win_diff * 0.025
            if abs(cover_diff) >= 0.2:
                better = match.get("home_hk") if cover_diff > 0 else match.get("away_hk")
                rate = h_rec.get("cover_rate") if cover_diff > 0 else a_rec.get("cover_rate")
                signals.append(f"{better} 近 {h_rec.get('count', 10)} 場亞盤贏盤率達 {rate}%，盤路走勢強勁")

        lineup = detail.get("lineup") or {}
        hv = lineup.get("home_value_wan_eur", 0)
        av = lineup.get("away_value_wan_eur", 0)
        if hv > 0 and av > 0:
            ratio = math.log((hv + 200.0) / (av + 200.0))
            squad_adj += max(-0.04, min(0.04, ratio * 0.022))
            if abs(hv - av) >= 1200:
                richer = match.get("home_hk") if hv > av else match.get("away_hk")
                signals.append(f"預計首發總身價 {match.get('home_hk')} €{hv/100:.1f}M 對 {match.get('away_hk')} €{av/100:.1f}M（{richer}紙面實力佔優）")

        inj = detail.get("injuries") or {}
        h_inj = len(inj.get("home") or [])
        a_inj = len(inj.get("away") or [])
        if h_inj != a_inj:
            inj_diff = a_inj - h_inj  # positive = away has more injuries -> helps home
            squad_adj += max(-0.045, min(0.045, inj_diff * 0.008))
            if abs(inj_diff) >= 3:
                hurt_team = match.get("away_hk") if a_inj > h_inj else match.get("home_hk")
                hurt_cnt = max(h_inj, a_inj)
                signals.append(f"{hurt_team} 傷停及禁賽名單多達 {hurt_cnt} 人，陣容完整度受損")

        tech = detail.get("tech_stats") or {}
        for row in tech.get("rows") or []:
            if row.get("label") == "入球":
                h10, a10 = row.get("home_10"), row.get("away_10")
                if h10 is not None and a10 is not None:
                    xg_home_adj += (float(h10) - 1.3) * 0.14
                    xg_away_adj += (float(a10) - 1.15) * 0.14

    # Apply bounded adjustments to vig-free probabilities
    total_shift = max(-0.09, min(0.09, drift_score_home + form_adj + squad_adj))
    p_home = max(0.06, min(0.88, p_home + total_shift))
    p_away = max(0.05, min(0.86, p_away - total_shift * 0.82))
    p_draw = max(0.08, min(0.42, 1.0 - p_home - p_away))
    norm = p_home + p_draw + p_away
    p_home, p_draw, p_away = p_home / norm, p_draw / norm, p_away / norm

    # 5. Poisson Expected Goals (xG) & Exact Score Matrix (波膽概率矩陣)
    lam_h, lam_a = solve_lambdas_from_market(
        p_home,
        p_draw,
        p_away,
        ou.get("live_line") or ou.get("open_line"),
        ou.get("live_over") or ou.get("open_over"),
        ou.get("live_under") or ou.get("open_under"),
        ah_live_line if ah_live_line is not None else ah_open_line,
        ah_live_h or ah_open_h,
        ah_live_a or ah_open_a,
    )
    lam_h = round(max(0.30, min(3.95, lam_h + xg_home_adj + total_shift * 0.7)), 2)
    lam_a = round(max(0.25, min(3.65, lam_a + xg_away_adj - total_shift * 0.6)), 2)

    score_probs = []
    p_over_line = 0.0
    ou_ref = float(ou.get("live_line") or ou.get("open_line") or 2.5)
    p_ah_home_cover = 0.0
    ah_ref = float(ah_live_line if ah_live_line is not None else (ah_open_line or 0.0))

    for gh in range(7):
        ph_g = poisson_pmf(gh, lam_h)
        for ga in range(7):
            pa_g = poisson_pmf(ga, lam_a)
            prob = ph_g * pa_g
            if gh <= 5 and ga <= 5:
                score_probs.append({"score": f"{gh}-{ga}", "prob": round(prob * 100, 1)})
            # Over/Under cover probability
            tot = gh + ga
            if tot > ou_ref + 0.1:
                p_over_line += prob
            elif abs(tot - ou_ref) <= 0.1:
                p_over_line += prob * 0.5
            # Asian Handicap Home cover probability (Titan007 positive ah_ref = Home gives ah_ref)
            margin = (gh - ga) - ah_ref
            if margin > 0.1:
                p_ah_home_cover += prob
            elif abs(margin) <= 0.1:
                p_ah_home_cover += prob * 0.5

    score_probs.sort(key=lambda x: x["prob"], reverse=True)
    top_scores = score_probs[:5]

    # Blend market water + Poisson cover for Asian Handicap & Over/Under pick
    if ah_live_h and ah_live_a and (ah_live_h + ah_live_a) > 0:
        mkt_ah_home = float(ah_live_a) / (float(ah_live_h) + float(ah_live_a))
        ah_home_prob = 0.58 * mkt_ah_home + 0.42 * p_ah_home_cover + total_shift * 0.35
    else:
        ah_home_prob = p_ah_home_cover + total_shift * 0.35
    ah_home_prob = max(0.32, min(0.74, ah_home_prob))

    pick_ah_side = "home" if ah_home_prob >= 0.50 else "away"
    pick_ah_conf = round((ah_home_prob if pick_ah_side == "home" else (1.0 - ah_home_prob)) * 100, 1)
    disp_line = ah_live_line if ah_live_line is not None else ah_open_line
    if disp_line is not None:
        side_team = match.get("home_hk", "主隊") if pick_ah_side == "home" else match.get("away_hk", "客隊")
        sign_str = (
            f"{-float(disp_line):+g}" if pick_ah_side == "home" else f"{float(disp_line):+g}"
        )
        if abs(float(disp_line)) < 1e-6:
            sign_str = "0"
        ah_pick_label = f"{side_team} ({sign_str})"
    else:
        ah_pick_label = f"{match.get('home_hk', '主隊')} 不敗" if p_home >= p_away else f"{match.get('away_hk', '客隊')} 受讓"

    ou_live_o = ou.get("live_over") or ou.get("open_over")
    ou_live_u = ou.get("live_under") or ou.get("open_under")
    if ou_live_o and ou_live_u and (ou_live_o + ou_live_u) > 0:
        mkt_over = float(ou_live_u) / (float(ou_live_o) + float(ou_live_u))
        over_prob = 0.55 * mkt_over + 0.45 * p_over_line
    else:
        over_prob = p_over_line
    over_prob = max(0.33, min(0.73, over_prob))
    ou_side = "大" if over_prob >= 0.505 else "細"
    ou_conf = round((over_prob if ou_side == "大" else (1.0 - over_prob)) * 100, 1)
    ou_pick_label = f"入球{ou_side} ({ou_ref:g}球)"

    # 1X2 Primary Verdict
    best_1x2 = max(
        (("主勝", p_home), ("和局", p_draw), ("客勝", p_away)),
        key=lambda item: item[1],
    )

    # Overall Confidence Index (55..94) & Star Rating (3..5)
    edge_strength = max(abs(ah_home_prob - 0.5), abs(over_prob - 0.5), max(p_home, p_away) - 0.36)
    confidence = int(round(min(93, max(56, 58 + edge_strength * 115 + abs(total_shift) * 120))))
    stars = 5 if confidence >= 80 else (4 if confidence >= 69 else 3)

    if not signals:
        signals.append(
            f"綜合外圍即時去水模型，{match.get('home_hk', '主隊')} 期望入球 {lam_h} 球 vs {match.get('away_hk', '客隊')} {lam_a} 球"
        )

    return {
        "home_prob": round(p_home * 100, 1),
        "draw_prob": round(p_draw * 100, 1),
        "away_prob": round(p_away * 100, 1),
        "xg_home": lam_h,
        "xg_away": lam_a,
        "xg_total": round(lam_h + lam_a, 2),
        "verdict_1x2": best_1x2[0],
        "ah_pick": ah_pick_label,
        "ah_side": pick_ah_side,
        "ah_prob": pick_ah_conf,
        "ou_pick": ou_pick_label,
        "ou_side": ou_side,
        "ou_prob": ou_conf,
        "top_scores": top_scores,
        "confidence": confidence,
        "stars": stars,
        "is_sharp_move": abs(drift_score_home) >= 0.018,
        "hkjc_edge": hkjc_edge,
        "signals": signals[:5],
    }
