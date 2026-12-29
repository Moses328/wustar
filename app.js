/* ==========================================================================
   球探預測 Pro — iOS 2026 Spatial Glass Frontend Controller (app.js)
   Real-time Titan007 + HKJC match stream, continuous Opening->Live water chart,
   HKJC sub-classifications, panlu H2H/form, 2D tactical pitch & quantitative AI.
   ========================================================================== */

(function () {
  "use strict";

  const state = {
    liveApiAvailable: false,
    overview: null,
    detailsCache: {},
    loadingDetailId: null,
    flashingIds: new Set(),

    mode: "outer",           // 'outer' | 'hkjc' | 'elite'
    outerStatus: "all",      // 'all' | 'live' | 'upcoming' | 'finished'
    outerLeague: "all",
    hkjcSub: "all",          // 'all' | 'focus' | 'elite' | 'sharp' | 'goals' | 'live_soon'
    eliteSub: "all",         // 'all' | 'hkjc_only' | 'ah_top' | 'ou_top'
    searchQuery: "",

    selectedMatchId: null,
    inspectorTab: "predict", // 'predict' | 'odds' | 'panlu' | 'lineup' | 'tech'
    oddsChartMarket: "eu",   // 'eu' | 'ah' | 'ou'
    oddsBookmakerKey: "hkjc",
    techWindow: "10",        // '10' | '3'
    chartHoverIndex: -1,
    chartPointsMeta: [],
  };

  // Deterministic club color from team name for crisp vector crest badges
  function teamColorPair(name, fallbackHex) {
    let hash = 0;
    const s = String(name || "FC");
    for (let i = 0; i < s.length; i++) {
      hash = ((hash << 5) - hash + s.charCodeAt(i)) | 0;
    }
    const hues = [198, 156, 352, 214, 34, 174, 12, 226, 145, 338];
    const h = hues[Math.abs(hash) % hues.length];
    if (fallbackHex && /^#[0-9a-f]{6}$/i.test(fallbackHex)) {
      return `linear-gradient(140deg, ${fallbackHex}, hsl(${h}, 68%, 34%))`;
    }
    return `linear-gradient(140deg, hsl(${h}, 76%, 46%), hsl(${(h + 24) % 360}, 70%, 30%))`;
  }

  function teamInitials(nameHk, nameEn) {
    const hk = String(nameHk || "").trim();
    if (hk.length >= 2) return hk.slice(0, 2);
    if (hk.length === 1) return hk;
    return String(nameEn || "FC").slice(0, 2).toUpperCase();
  }

  function esc(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtOdds(v, digits = 2) {
    if (v == null || v === "" || Number.isNaN(Number(v))) return "—";
    return Number(v).toFixed(digits);
  }

  function deltaArrowHtml(openVal, liveVal) {
    if (openVal == null || liveVal == null) return "";
    const diff = Number(liveVal) - Number(openVal);
    if (diff <= -0.006) return `<span class="delta-down">↓</span>`;
    if (diff >= 0.006) return `<span class="delta-up">↑</span>`;
    return "";
  }

  // -------------------------------------------------------------------------
  // AUTOMATIC CONTINUOUS 8-SECOND WATER-LEVEL STREAM (ZERO MANUAL CLICKS)
  // -------------------------------------------------------------------------
  const AUTO_POLL_SEC = 8;
  let autoCountdown = AUTO_POLL_SEC;
  let isFetchingNow = false;

  function updateAutoCapsule(fetching = false) {
    const cap = document.getElementById("auto-stream-indicator");
    const lbl = document.getElementById("auto-countdown-label");
    if (!cap || !lbl) return;
    cap.classList.toggle("is-fetching", fetching);
    if (fetching) {
      lbl.textContent = "自動抓取水位中…";
    } else if (state.liveApiAvailable) {
      lbl.textContent = `自動抓取中 · ${autoCountdown}s`;
    } else {
      lbl.textContent = "實盤快照模式";
    }
  }

  async function loadOverview() {
    if (isFetchingNow) return;
    isFetchingNow = true;
    updateAutoCapsule(true);

    try {
      const res = await fetch("/api/matches", { method: "GET", cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      state.liveApiAvailable = true;
      applyOverviewData(data);
    } catch (_err) {
      if (!state.overview && window.__YUCE_SNAPSHOT__ && window.__YUCE_SNAPSHOT__.overview) {
        state.liveApiAvailable = false;
        Object.assign(state.detailsCache, window.__YUCE_SNAPSHOT__.details || {});
        applyOverviewData(window.__YUCE_SNAPSHOT__.overview);
      }
    } finally {
      isFetchingNow = false;
      autoCountdown = AUTO_POLL_SEC;
      updateAutoCapsule(false);
    }
  }

  function applyOverviewData(data) {
    state.overview = data;
    const statusLbl = document.getElementById("sync-status-label");
    if (statusLbl) {
      const modeTag = state.liveApiAvailable ? "球探自動抓取 · 初→即水位實時更新" : "球探實盤快照模式";
      statusLbl.textContent = `${modeTag} · ${data.updated_at || ""}`;
    }

    const c = data.counts || {};
    const elOuter = document.getElementById("cnt-mode-outer");
    const elHkjc = document.getElementById("cnt-mode-hkjc");
    const elElite = document.getElementById("cnt-mode-elite");
    if (elOuter) elOuter.textContent = c.total_outer || 0;
    if (elHkjc) elHkjc.textContent = c.hkjc_total || 0;
    const eliteCnt = (data.matches || []).filter(
      (m) => m.status.group !== "finished" && (m.prediction?.confidence || 0) >= 72
    ).length;
    if (elElite) elElite.textContent = eliteCnt;

    // Auto-select default spotlight match on initial load
    const filtered = getFilteredMatches();
    if (!state.selectedMatchId || !data.matches.some((m) => m.id === state.selectedMatchId)) {
      const preferred =
        filtered.find((m) => m.id === "3008439") ||
        filtered.find((m) => m.is_hkjc && m.status.group !== "finished") ||
        filtered[0] ||
        data.matches[0];
      if (preferred) {
        state.selectedMatchId = preferred.id;
        ensureMatchDetail(preferred.id, false);
      }
    }

    renderSubfilters();
    renderTicker();
    renderMatchStream();
    renderInspector();
  }

  async function ensureMatchDetail(matchId, forceRefresh = false) {
    if (!matchId) return;
    if (!forceRefresh && state.detailsCache[matchId]) {
      pickDefaultBookmakerForMatch(matchId);
      renderInspector();
      return;
    }
    if (!state.liveApiAvailable) {
      renderInspector();
      return;
    }

    state.loadingDetailId = matchId;
    renderInspector();
    try {
      const res = await fetch(`/api/match/${encodeURIComponent(matchId)}?refresh=${forceRefresh ? "1" : "0"}`, {
        cache: "no-store",
      });
      if (res.ok) {
        const det = await res.json();
        state.detailsCache[matchId] = det;
        if (state.overview && det.prediction) {
          const m = state.overview.matches.find((x) => x.id === matchId);
          if (m) m.prediction = det.prediction;
        }
        pickDefaultBookmakerForMatch(matchId);
      }
    } catch (_e) {
      // Keep graceful overview-level display if offline
    } finally {
      if (state.loadingDetailId === matchId) state.loadingDetailId = null;
      renderMatchStream();
      renderInspector();
    }
  }

  function pickDefaultBookmakerForMatch(matchId) {
    const det = state.detailsCache[matchId];
    const hists = det?.eu_detail?.histories || {};
    if (hists[state.oddsBookmakerKey]?.length) return;
    for (const k of ["hkjc", "macauslot", "bet365", "williamhill", "ladbrokes", "easybets"]) {
      if (hists[k]?.length) {
        state.oddsBookmakerKey = k;
        return;
      }
    }
  }

  function connectLiveStream() {
    try {
      const es = new EventSource("/api/stream");
      es.onmessage = async (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "sync") {
            (msg.flashes || []).forEach((fl) => state.flashingIds.add(fl.match_id));
            await loadOverview();
            if (state.selectedMatchId && state.liveApiAvailable) {
              ensureMatchDetail(state.selectedMatchId, false);
            }
            setTimeout(() => {
              state.flashingIds.clear();
            }, 1800);
          }
        } catch (_e) {}
      };
      es.onerror = () => {
        es.close();
      };
    } catch (_e) {}

    // Smooth 1-second auto-countdown & automatic 8-second continuous fetch
    setInterval(async () => {
      if (!state.liveApiAvailable || isFetchingNow) return;
      autoCountdown -= 1;
      if (autoCountdown <= 0) {
        await loadOverview();
        if (state.selectedMatchId && state.liveApiAvailable) {
          ensureMatchDetail(state.selectedMatchId, false);
        }
      } else {
        updateAutoCapsule(false);
      }
    }, 1000);
  }

  // -------------------------------------------------------------------------
  // FILTERING & SUB-CLASSIFICATIONS (外圍全盤 vs 香港馬會專區 6大細分 vs AI重心榜)
  // -------------------------------------------------------------------------
  function getFilteredMatches() {
    const all = state.overview?.matches || [];
    const q = state.searchQuery.trim().toLowerCase();

    let list = all.filter((m) => {
      if (q) {
        const hay = `${m.home_hk} ${m.away_hk} ${m.home_en} ${m.away_en} ${m.league_hk} ${m.hkjc_code}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }

      if (state.mode === "hkjc") {
        if (!m.is_hkjc) return false;
        if (state.hkjcSub !== "all" && !(m.hkjc_tags || []).includes(state.hkjcSub)) {
          return false;
        }
        return true;
      }

      if (state.mode === "elite") {
        if (m.status.group === "finished") return false;
        const conf = m.prediction?.confidence || 0;
        if (conf < 68) return false;
        if (state.eliteSub === "hkjc_only" && !m.is_hkjc) return false;
        if (state.eliteSub === "ah_top" && (m.prediction?.ah_prob || 0) < 58) return false;
        if (state.eliteSub === "ou_top" && (m.prediction?.ou_prob || 0) < 57) return false;
        return true;
      }

      // Outer mode
      if (state.outerStatus !== "all" && m.status.group !== state.outerStatus) return false;
      if (state.outerLeague !== "all" && m.league_hk !== state.outerLeague) return false;
      return true;
    });

    if (state.mode === "elite") {
      list = list.slice().sort((a, b) => (b.prediction?.confidence || 0) - (a.prediction?.confidence || 0));
    } else {
      // Order: live first, then upcoming by kickoff, then finished
      const rankGrp = { live: 0, upcoming: 1, postponed: 2, finished: 3 };
      list = list.slice().sort((a, b) => {
        const ga = rankGrp[a.status.group] ?? 2;
        const gb = rankGrp[b.status.group] ?? 2;
        if (ga !== gb) return ga - gb;
        return (a.status.kickoff_epoch || 0) - (b.status.kickoff_epoch || 0);
      });
    }
    return list;
  }

  function renderSubfilters() {
    const wrap = document.getElementById("subfilter-chips");
    if (!wrap || !state.overview) return;
    const c = state.overview.counts || {};

    if (state.mode === "hkjc") {
      const hkjcTabs = [
        { id: "all", label: "全部馬會賽事", cnt: c.hkjc_total || 0 },
        { id: "focus", label: "一級焦點聯賽", cnt: c.hkjc_focus || 0 },
        { id: "elite", label: "AI 高信心重心", cnt: c.hkjc_elite || 0 },
        { id: "sharp", label: "初→即水位異動", cnt: c.hkjc_sharp || 0 },
        { id: "goals", label: "入球大細精選", cnt: c.hkjc_goals || 0 },
        { id: "live_soon", label: "即場滾球 / 臨場", cnt: c.hkjc_live_soon || 0 },
      ];
      wrap.innerHTML = hkjcTabs
        .map(
          (t) => `
          <button type="button" class="filter-chip hkjc-chip tabular ${state.hkjcSub === t.id ? "is-active" : ""}" data-hkjc-sub="${t.id}">
            <span>${esc(t.label)}</span>
            <span>(${t.cnt})</span>
          </button>`
        )
        .join("");
      return;
    }

    if (state.mode === "elite") {
      const eliteTabs = [
        { id: "all", label: "全部高信心重心" },
        { id: "hkjc_only", label: "馬會足智彩重心" },
        { id: "ah_top", label: "讓球亞盤強勢" },
        { id: "ou_top", label: "入球大細強勢" },
      ];
      wrap.innerHTML = eliteTabs
        .map(
          (t) => `
          <button type="button" class="filter-chip ${state.eliteSub === t.id ? "is-active" : ""}" data-elite-sub="${t.id}">
            <span>${esc(t.label)}</span>
          </button>`
        )
        .join("");
      return;
    }

    // Outer full-slate mode: Status chips + Top League chips
    const stTabs = [
      { id: "all", label: `全部外圍 (${c.total_outer || 0})` },
      { id: "live", label: `即場滾球 (${c.live || 0})` },
      { id: "upcoming", label: `未開賽 (${c.upcoming || 0})` },
      { id: "finished", label: "已完場" },
    ];
    const leagues = (state.overview.leagues || []).slice(0, 14);
    const stHtml = stTabs
      .map(
        (t) => `
        <button type="button" class="filter-chip tabular ${state.outerStatus === t.id ? "is-active" : ""}" data-outer-status="${t.id}">
          <span>${esc(t.label)}</span>
        </button>`
      )
      .join("");

    const lgAllBtn = `
      <button type="button" class="filter-chip ${state.outerLeague === "all" ? "is-active" : ""}" data-outer-league="all">
        <span>所有聯賽</span>
      </button>`;

    const lgHtml = leagues
      .map(
        (lg) => `
        <button type="button" class="filter-chip tabular ${state.outerLeague === lg.name ? "is-active" : ""}" data-outer-league="${esc(lg.name)}">
          <span class="league-dot" style="background:${esc(lg.color)}"></span>
          <span>${esc(lg.name)}</span>
          <span>${lg.count}</span>
        </button>`
      )
      .join("");

    wrap.innerHTML = stHtml + `<span style="opacity:.25;padding:0 2px">|</span>` + lgAllBtn + lgHtml;
  }

  function renderTicker() {
    const box = document.getElementById("ticker-items-container");
    if (!box || !state.overview) return;
    const changes = state.overview.recent_changes || [];

    if (changes.length > 0) {
      box.innerHTML = changes
        .map((ch) => {
          const cls = ch.dir === "down" ? "delta-down" : "delta-up";
          const arrow = ch.dir === "down" ? "↓" : "↑";
          return `
            <span class="ticker-item" data-jump-match="${esc(ch.match_id)}">
              <strong>[${esc(ch.league)}]</strong>
              <span>${esc(ch.match)}</span>
              <span>${esc(ch.market)}</span>
              <span class="${cls}">${fmtOdds(ch.old)} → ${fmtOdds(ch.new)} ${arrow}</span>
              <span style="opacity:.55">${esc(ch.time)}</span>
            </span>`;
        })
        .join("");
      return;
    }

    // Before live delta changes accumulate, showcase sharpest Opening -> Current water drops right from today's slate
    const movers = (state.overview.matches || [])
      .filter((m) => {
        const ah = m.odds?.ah || {};
        return ah.open_home != null && ah.live_home != null && Math.abs(ah.live_home - ah.open_home) >= 0.03;
      })
      .slice(0, 10);

    if (movers.length > 0) {
      box.innerHTML = movers
        .map((m) => {
          const ah = m.odds.ah;
          const down = ah.live_home < ah.open_home;
          return `
            <span class="ticker-item" data-jump-match="${esc(m.id)}">
              <strong>[${esc(m.league_hk)}]</strong>
              <span>${esc(m.home_hk)} vs ${esc(m.away_hk)}</span>
              <span>初→即主水</span>
              <span class="${down ? "delta-down" : "delta-up"}">${fmtOdds(ah.open_home)} → ${fmtOdds(ah.live_home)} ${down ? "↓" : "↑"}</span>
            </span>`;
        })
        .join("");
    }
  }

  // -------------------------------------------------------------------------
  // LEFT PANE: LIVE MATCH & WATER-LEVEL STREAM
  // -------------------------------------------------------------------------
  function renderMatchStream() {
    const listEl = document.getElementById("match-list-container");
    const titleEl = document.getElementById("stream-summary-title");
    const dateEl = document.getElementById("stream-date-badge");
    if (!listEl || !state.overview) return;

    const matches = getFilteredMatches();
    const modeNames = {
      outer: "外圍全盤賽事",
      hkjc: "香港馬會（足智彩）細分賽事",
      elite: "AI 量化高信心重心榜",
    };
    if (titleEl) titleEl.textContent = `${modeNames[state.mode]} · 共 ${matches.length} 場`;
    if (dateEl) dateEl.textContent = state.overview.date_label || "";

    if (!matches.length) {
      listEl.innerHTML = `
        <div class="surface-tile" style="text-align:center;padding:34px 16px;color:var(--text-tertiary)">
          沒有符合當前篩選條件的賽事，請切換上方細分標籤或清空搜尋關鍵字。
        </div>`;
      return;
    }

    listEl.innerHTML = matches
      .map((m) => {
        const isSel = m.id === state.selectedMatchId;
        const isFlash = state.flashingIds.has(m.id);
        const st = m.status || {};
        const isLive = st.group === "live";
        const ah = m.odds?.ah || {};
        const ou = m.odds?.ou || {};
        const eu = m.odds?.eu || {};
        const pred = m.prediction || {};

        const curAhH = isLive && ah.run_home ? ah.run_home : ah.live_home;
        const curAhA = isLive && ah.run_away ? ah.run_away : ah.live_away;
        const curAhLineCn = isLive && ah.run_line != null ? ah.run_line_cn : ah.live_line_cn;

        const curOuO = isLive && ou.run_over ? ou.run_over : ou.live_over;
        const curOuLineCn = ou.live_line_cn || ou.open_line_cn || "—";

        const hkjcLive = m.hkjc?.live;
        const euFallback = eu.live || eu.open;

        const scoreHtml =
          st.group === "upcoming" || m.home_score == null
            ? `<div class="score-box tabular" style="font-size:13px;color:var(--text-secondary)">${esc(m.kickoff)}</div>`
            : `<div class="score-box tabular">${m.home_score} : ${m.away_score}</div>`;

        return `
          <article class="match-row ${isSel ? "is-selected" : ""} ${isFlash ? "is-flashing" : ""}" data-match-id="${esc(m.id)}">
            <div class="row-top">
              <div class="row-meta-left">
                <span class="league-tag">
                  <span class="league-dot" style="background:${esc(m.league_color)}"></span>
                  <span>${esc(m.league_hk)}</span>
                </span>
                ${m.is_hkjc ? `<span class="hkjc-badge">香港馬會 ${esc(m.hkjc_code)}</span>` : ""}
                <span class="status-pill tabular ${isLive ? "is-live" : ""}">
                  ${isLive ? "● " : ""}${esc(st.label)} ${!isLive && m.date_md ? `(${esc(m.date_md)} ${esc(m.kickoff)})` : ""}
                </span>
              </div>
              <span class="conf-badge tabular">信心 ${pred.confidence || 65}%</span>
            </div>

            <div class="row-teams">
              <div class="team-side">
                <div class="team-crest" style="background:${teamColorPair(m.home_hk, m.league_color)}">${esc(teamInitials(m.home_hk, m.home_en))}</div>
                <div class="team-name-wrap">
                  <span class="team-name">${esc(m.home_hk)}</span>
                  ${m.home_rank ? `<span class="team-rank tabular">[${esc(m.home_rank)}]</span>` : ""}
                  ${m.home_red > 0 ? `<span class="card-chip red tabular">${m.home_red}</span>` : ""}
                </div>
              </div>

              ${scoreHtml}

              <div class="team-side is-away">
                <div class="team-name-wrap" style="justify-content:flex-end">
                  ${m.away_red > 0 ? `<span class="card-chip red tabular">${m.away_red}</span>` : ""}
                  ${m.away_rank ? `<span class="team-rank tabular">[${esc(m.away_rank)}]</span>` : ""}
                  <span class="team-name">${esc(m.away_hk)}</span>
                </div>
                <div class="team-crest" style="background:${teamColorPair(m.away_hk)}">${esc(teamInitials(m.away_hk, m.away_en))}</div>
              </div>
            </div>

            <div class="row-waters tabular">
              <div class="water-cell">
                <div class="water-lbl">
                  <span>亞盤初→即</span>
                  <span>${ah.open_home != null ? `初 ${fmtOdds(ah.open_home)}` : ""}</span>
                </div>
                <div class="water-val">
                  ${esc(curAhLineCn || "未開盤")}
                  ${curAhH != null ? ` · ${fmtOdds(curAhH)}${deltaArrowHtml(ah.open_home, curAhH)} / ${fmtOdds(curAhA)}` : ""}
                </div>
              </div>

              <div class="water-cell">
                <div class="water-lbl">
                  <span>大小初→即</span>
                  <span>${ou.open_over != null ? `初 ${fmtOdds(ou.open_over)}` : ""}</span>
                </div>
                <div class="water-val">
                  ${esc(curOuLineCn)}
                  ${curOuO != null ? ` · 大 ${fmtOdds(curOuO)}${deltaArrowHtml(ou.open_over, curOuO)}` : ""}
                </div>
              </div>

              <div class="water-cell">
                <div class="water-lbl">
                  <span>${hkjcLive ? "馬會主客和" : "外圍歐賠"}</span>
                  <span>${m.hkjc?.return_rate ? `返${m.hkjc.return_rate}%` : "1X2"}</span>
                </div>
                <div class="water-val">
                  ${
                    hkjcLive
                      ? `${fmtOdds(hkjcLive[0])} / ${fmtOdds(hkjcLive[1])} / ${fmtOdds(hkjcLive[2])}`
                      : euFallback
                      ? `${fmtOdds(euFallback[0])} / ${fmtOdds(euFallback[1])} / ${fmtOdds(euFallback[2])}`
                      : "待開盤"
                  }
                </div>
              </div>
            </div>

            <div class="row-verdict tabular">
              <span>AI 推介：<span class="verdict-pick">${esc(pred.ah_pick || "—")}</span> · ${esc(pred.ou_pick || "—")}</span>
              <span>xG ${pred.xg_home ?? "—"} : ${pred.xg_away ?? "—"}</span>
            </div>
          </article>`;
      })
      .join("");
  }

  // -------------------------------------------------------------------------
  // RIGHT PANE: DEEP MATCH INSPECTOR
  // -------------------------------------------------------------------------
  function getSelectedMatch() {
    if (!state.overview || !state.selectedMatchId) return null;
    return state.overview.matches.find((m) => m.id === state.selectedMatchId) || null;
  }

  function renderInspector() {
    const heroBox = document.getElementById("inspector-hero-container");
    const bodyBox = document.getElementById("inspector-body-container");
    if (!heroBox || !bodyBox) return;

    const m = getSelectedMatch();
    if (!m) {
      heroBox.innerHTML = "";
      bodyBox.innerHTML = `<div class="surface-tile" style="color:var(--text-tertiary)">請從左側選擇一場賽事查看球探深度數據與水位走勢。</div>`;
      return;
    }

    const det = state.detailsCache[m.id] || null;
    const pred = det?.prediction || m.prediction || {};
    const st = m.status || {};
    const isLive = st.group === "live";

    const centerMain =
      st.group === "upcoming" || m.home_score == null
        ? esc(m.kickoff)
        : `${m.home_score} : ${m.away_score}`;

    heroBox.innerHTML = `
      <div class="hero-header">
        <div class="hero-meta-bar tabular">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span class="league-tag">
              <span class="league-dot" style="background:${esc(m.league_color)}"></span>
              <span>${esc(m.league_hk)}</span>
            </span>
            ${m.is_hkjc ? `<span class="hkjc-badge">香港馬會足智彩 ${esc(m.hkjc_code)}</span>` : `<span class="status-pill">外圍賽事 #${esc(m.id)}</span>`}
            <span class="status-pill ${isLive ? "is-live" : ""}">${esc(m.date_md)} ${esc(m.kickoff)} · ${esc(st.label)}</span>
            ${m.ht_score ? `<span>(半場 ${esc(m.ht_score)})</span>` : ""}
            ${m.home_corner != null ? `<span>角球 ${m.home_corner}-${m.away_corner}</span>` : ""}
          </div>
          <span class="auto-stream-capsule tabular" style="height:27px;font-size:11px;padding:0 10px">
            <span class="live-dot"></span>
            <span>${state.loadingDetailId === m.id ? "自動爬取球探中…" : "水位自動追蹤中"}</span>
          </span>
        </div>

        <div class="hero-matchup">
          <div class="hero-team">
            <div class="hero-crest" style="background:${teamColorPair(m.home_hk, m.league_color)}">${esc(teamInitials(m.home_hk, m.home_en))}</div>
            <div>
              <div class="hero-team-title">${esc(m.home_hk)}</div>
              <div class="hero-team-sub">${esc(m.home_en || "")} ${m.home_rank ? `· 排名 #${esc(m.home_rank)}` : ""}</div>
            </div>
          </div>

          <div class="hero-score-center tabular">
            <div class="hero-score-num">${centerMain}</div>
            <div class="hero-xg-line">期望入球 xG ${pred.xg_home ?? "—"} : ${pred.xg_away ?? "—"}</div>
          </div>

          <div class="hero-team is-away">
            <div class="hero-crest" style="background:${teamColorPair(m.away_hk)}">${esc(teamInitials(m.away_hk, m.away_en))}</div>
            <div>
              <div class="hero-team-title">${esc(m.away_hk)}</div>
              <div class="hero-team-sub">${m.away_rank ? `排名 #${esc(m.away_rank)} · ` : ""}${esc(m.away_en || "")}</div>
            </div>
          </div>
        </div>

        <div class="prob-bar-wrap tabular">
          <div class="prob-labels">
            <span style="color:var(--accent-cyan)">主勝 ${pred.home_prob ?? 33}%</span>
            <span style="color:var(--text-secondary)">和局 ${pred.draw_prob ?? 33}%</span>
            <span style="color:var(--accent-hkjc)">客勝 ${pred.away_prob ?? 33}%</span>
          </div>
          <div class="prob-track">
            <div class="prob-seg-home" style="width:${pred.home_prob || 34}%"></div>
            <div class="prob-seg-draw" style="width:${pred.draw_prob || 33}%"></div>
            <div class="prob-seg-away" style="width:${pred.away_prob || 33}%"></div>
          </div>
        </div>
      </div>`;

    const refreshBtn = document.getElementById("btn-refresh-this-match");
    if (refreshBtn) {
      refreshBtn.onclick = () => ensureMatchDetail(m.id, true);
    }

    // Highlight active tab button
    document.querySelectorAll(".insp-tab").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.tab === state.inspectorTab);
    });

    if (state.inspectorTab === "predict") {
      bodyBox.innerHTML = renderTabPredict(m, det, pred);
    } else if (state.inspectorTab === "odds") {
      bodyBox.innerHTML = renderTabOdds(m, det);
      requestAnimationFrame(() => drawOddsCanvas(m, det));
      wireOddsTabControls(m, det);
    } else if (state.inspectorTab === "panlu") {
      bodyBox.innerHTML = renderTabPanlu(m, det);
    } else if (state.inspectorTab === "lineup") {
      bodyBox.innerHTML = renderTabLineup(m, det);
      wirePlayerPopovers(det);
    } else if (state.inspectorTab === "tech") {
      bodyBox.innerHTML = renderTabTech(m, det);
      wireTechControls(m, det);
    }
  }

  // --- TAB 1: AI QUANTITATIVE PREDICTION ---
  function renderTabPredict(m, det, pred) {
    const topScores = pred.top_scores || [];
    const hkEdge = pred.hkjc_edge;
    const ah = m.odds?.ah || {};
    const ou = m.odds?.ou || {};

    const hkjcCompareHtml = hkEdge
      ? `
        <div class="surface-tile tabular">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
            <span class="tile-kicker" style="color:var(--accent-hkjc);font-weight:700">香港馬會 vs 外圍去水差價分析</span>
            <span class="hkjc-badge">返還率 ${hkEdge.return_rate}%</span>
          </div>
          <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;font-size:12px">
            <div>主勝賠率 <strong>${fmtOdds(hkEdge.home_odds)}</strong> <span style="color:var(--text-tertiary)">(${hkEdge.home_guard_pct >= 0 ? "+" : ""}${hkEdge.home_guard_pct}% 防守偏差)</span></div>
            <div>和局賠率 <strong>${fmtOdds(hkEdge.draw_odds)}</strong></div>
            <div>客勝賠率 <strong>${fmtOdds(hkEdge.away_odds)}</strong> <span style="color:var(--text-tertiary)">(${hkEdge.away_guard_pct >= 0 ? "+" : ""}${hkEdge.away_guard_pct}% 防守偏差)</span></div>
          </div>
        </div>`
      : "";

    return `
      <div class="rec-grid tabular">
        <div class="surface-tile">
          <div class="tile-kicker">讓球亞盤量化重心</div>
          <div class="tile-main" style="color:var(--accent-cyan)">${esc(pred.ah_pick || "—")}</div>
          <div class="tile-sub">預估贏盤率 ${pred.ah_prob || 55}% · 即時盤 ${esc(ah.live_line_cn || "—")}</div>
        </div>

        <div class="surface-tile">
          <div class="tile-kicker">大小球泊松模型</div>
          <div class="tile-main" style="color:var(--accent-hkjc)">${esc(pred.ou_pick || "—")}</div>
          <div class="tile-sub">命中機率 ${pred.ou_prob || 54}% · 總期望入球 ${pred.xg_total || "—"} 球</div>
        </div>

        <div class="surface-tile">
          <div class="tile-kicker">標準盤首選 & 信心指數</div>
          <div class="tile-main" style="color:var(--accent-gold)">${esc(pred.verdict_1x2 || "主勝")} · ${pred.confidence || 68}%</div>
          <div class="tile-sub">${"★".repeat(pred.stars || 4)}${"☆".repeat(5 - (pred.stars || 4))} 綜合六因子評級</div>
        </div>
      </div>

      ${hkjcCompareHtml}

      <div class="surface-tile">
        <div class="tile-kicker">球探實時數據量化依據（自動綜合水位異動、往績贏盤率、首發身價與傷停）</div>
        <ul class="signal-list">
          ${(pred.signals || [])
            .map(
              (sig) => `
              <li class="signal-item">
                <span class="signal-bullet"></span>
                <span>${esc(sig)}</span>
              </li>`
            )
            .join("")}
        </ul>
      </div>

      <div class="surface-tile tabular">
        <div class="tile-kicker">泊松雙變量模型 — 最可能波膽比分 Top 5</div>
        <div class="score-chips">
          ${topScores
            .map(
              (s) => `
              <div class="score-pill">
                <strong>${esc(s.score)}</strong>
                <span>${s.prob}%</span>
              </div>`
            )
            .join("")}
        </div>
      </div>`;
  }

  // --- TAB 2: CONTINUOUS OPENING -> LIVE WATER TRAJECTORY & MULTI-BOOKMAKER MATRIX ---
  function getActiveChartSeries(m, det) {
    const ah = m.odds?.ah || {};
    const ou = m.odds?.ou || {};
    const rec = det?.recorded_ticks || {};

    if (state.oddsChartMarket === "ah") {
      const pts = (rec.ah && rec.ah.length >= 2)
        ? rec.ah.map((p) => ({ time: p.time, a: p.v1, b: p.v2, mid: p.line, stage: p.stage }))
        : [
            { time: "初盤", a: ah.open_home, b: ah.open_away, mid: ah.open_line, stage: "初盤" },
            { time: "即時", a: ah.live_home ?? ah.open_home, b: ah.live_away ?? ah.open_away, mid: ah.live_line ?? ah.open_line, stage: "即時" },
            ...(ah.run_home ? [{ time: "滾球即時", a: ah.run_home, b: ah.run_away, mid: ah.run_line, stage: "滾球" }] : []),
          ].filter((x) => x.a != null && x.b != null);
      return {
        title: "讓球亞盤水位走勢（初盤 → 即時連續追蹤）",
        labels: ["主隊水位", "客隊水位"],
        points: pts,
        is3Way: false,
      };
    }

    if (state.oddsChartMarket === "ou") {
      const pts = (rec.ou && rec.ou.length >= 2)
        ? rec.ou.map((p) => ({ time: p.time, a: p.v1, b: p.v2, mid: p.line, stage: p.stage }))
        : [
            { time: "初盤", a: ou.open_over, b: ou.open_under, mid: ou.open_line, stage: "初盤" },
            { time: "即時", a: ou.live_over ?? ou.open_over, b: ou.live_under ?? ou.open_under, mid: ou.live_line ?? ou.open_line, stage: "即時" },
            ...(ou.run_over ? [{ time: "滾球即時", a: ou.run_over, b: ou.run_under, mid: ou.run_line, stage: "滾球" }] : []),
          ].filter((x) => x.a != null && x.b != null);
      return {
        title: "大小球水位走勢（初盤 → 即時連續追蹤）",
        labels: ["大球水位", "細球水位"],
        points: pts,
        is3Way: false,
      };
    }

    // 1X2 timestamped bookmaker history from 1x2d.titan007.com
    const hists = det?.eu_detail?.histories || {};
    const rawTicks = hists[state.oddsBookmakerKey] || [];
    if (rawTicks.length > 0) {
      // Sample cleanly up to 36 chronological points keeping opening & latest live exact
      let sampled = rawTicks;
      if (rawTicks.length > 36) {
        const step = (rawTicks.length - 1) / 35;
        sampled = [];
        for (let i = 0; i < 35; i++) sampled.push(rawTicks[Math.round(i * step)]);
        sampled.push(rawTicks[rawTicks.length - 1]);
      }
      return {
        title: `標準歐賠逐時水位走勢（共 ${rawTicks.length} 次變水紀錄）`,
        labels: ["主勝", "和局", "客勝"],
        points: sampled.map((t) => ({ time: t.time, a: t.home, mid: t.draw, b: t.away, stage: t.stage })),
        rawTicks,
        is3Way: true,
      };
    }

    const eu = m.odds?.eu || {};
    const hk = m.hkjc;
    const baseOpen = hk?.open || eu.open || [];
    const baseLive = hk?.live || eu.live || [];
    const pts = [];
    if (baseOpen.length >= 3 && baseOpen[0]) pts.push({ time: "初盤", a: baseOpen[0], mid: baseOpen[1], b: baseOpen[2], stage: "初盤" });
    if (baseLive.length >= 3 && baseLive[0]) pts.push({ time: "即時", a: baseLive[0], mid: baseLive[1], b: baseLive[2], stage: "即時" });
    return {
      title: "標準主客和初盤 → 即時走勢",
      labels: ["主勝", "和局", "客勝"],
      points: pts,
      rawTicks: [],
      is3Way: true,
    };
  }

  function renderTabOdds(m, det) {
    const euBooks = det?.eu_detail?.bookmakers || [];
    const hists = det?.eu_detail?.histories || {};
    const xmlBooks = Object.values(m.bookmakers || {});
    const series = getActiveChartSeries(m, det);

    const bkSelectorHtml =
      state.oddsChartMarket === "eu" && euBooks.length
        ? `
          <div class="chip-scroll">
            ${euBooks
              .filter((b) => (hists[b.key] || []).length > 0)
              .map(
                (b) => `
                <button type="button" class="filter-chip ${state.oddsBookmakerKey === b.key ? "is-active" : ""}" data-odds-bk="${esc(b.key)}">
                  <span>${esc(b.name)}</span>
                  <span class="tabular" style="opacity:.7">(${(hists[b.key] || []).length})</span>
                </button>`
              )
              .join("")}
          </div>`
        : "";

    // Build chronological tick log table (latest 14 ticks)
    const tickRows = (series.rawTicks && series.rawTicks.length
      ? series.rawTicks.slice().reverse().slice(0, 14)
      : series.points.slice().reverse()
    );

    return `
      <div class="surface-tile" style="display:flex;flex-direction:column;gap:10px">
        <div class="chart-toolbar">
          <div class="segmented-capsule">
            <button type="button" class="seg-btn ${state.oddsChartMarket === "eu" ? "is-active" : ""}" data-chart-mkt="eu" style="padding:5px 12px;font-size:12px">主客和 (含馬會)</button>
            <button type="button" class="seg-btn ${state.oddsChartMarket === "ah" ? "is-active" : ""}" data-chart-mkt="ah" style="padding:5px 12px;font-size:12px">讓球亞盤水位</button>
            <button type="button" class="seg-btn ${state.oddsChartMarket === "ou" ? "is-active" : ""}" data-chart-mkt="ou" style="padding:5px 12px;font-size:12px">大小球水位</button>
          </div>
          <span class="tile-kicker tabular" id="chart-hover-readout">${esc(series.title)}</span>
        </div>

        ${bkSelectorHtml}

        <div class="canvas-frame">
          <canvas id="odds-trend-canvas"></canvas>
        </div>
      </div>

      ${
        xmlBooks.length
          ? `
        <div class="surface-tile">
          <div class="tile-kicker" style="margin-bottom:8px">主流外圍莊家 — 讓球亞盤 & 大小球即時水位橫向對照</div>
          <div class="data-table-wrap tabular">
            <table class="data-table">
              <thead>
                <tr>
                  <th>莊家</th>
                  <th>初盤讓球</th>
                  <th>即時讓球盤</th>
                  <th>主水 / 客水</th>
                  <th>大小球盤</th>
                  <th>大水 / 細水</th>
                </tr>
              </thead>
              <tbody>
                ${xmlBooks
                  .map(
                    (bk) => `
                  <tr>
                    <td><strong>${esc(bk.name)}</strong></td>
                    <td>${esc(bk.ah_open_line != null ? bk.ah_open_line : "—")}</td>
                    <td>${esc(bk.ah_live_line_cn || "—")}</td>
                    <td><strong>${fmtOdds(bk.ah_home)}</strong> / ${fmtOdds(bk.ah_away)}</td>
                    <td>${bk.ou_live_line != null ? `${bk.ou_live_line} 球` : "—"}</td>
                    <td><strong>${fmtOdds(bk.ou_over)}</strong> / ${fmtOdds(bk.ou_under)}</td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>`
          : ""
      }

      ${
        euBooks.length
          ? `
        <div class="surface-tile">
          <div class="tile-kicker" style="margin-bottom:8px">香港馬會與國際莊家 — 初盤 vs 即時賠率及凱利指數 (Kelly)</div>
          <div class="data-table-wrap tabular">
            <table class="data-table">
              <thead>
                <tr>
                  <th>莊家</th>
                  <th>初盤 (主/和/客)</th>
                  <th>即時 (主/和/客)</th>
                  <th>返還率</th>
                  <th>凱利指數</th>
                </tr>
              </thead>
              <tbody>
                ${euBooks
                  .map(
                    (b) => `
                  <tr style="${b.key === "hkjc" ? "background:var(--accent-hkjc-soft)" : ""}">
                    <td><strong>${esc(b.name)}</strong></td>
                    <td>${fmtOdds(b.open[0])} / ${fmtOdds(b.open[1])} / ${fmtOdds(b.open[2])}</td>
                    <td>
                      <strong>${fmtOdds(b.live[0])}</strong>${deltaArrowHtml(b.open[0], b.live[0])} /
                      <strong>${fmtOdds(b.live[1])}</strong>${deltaArrowHtml(b.open[1], b.live[1])} /
                      <strong>${fmtOdds(b.live[2])}</strong>${deltaArrowHtml(b.open[2], b.live[2])}
                    </td>
                    <td>${b.return_rate ? `${b.return_rate}%` : "—"}</td>
                    <td>${b.kelly ? `${fmtOdds(b.kelly[0])} · ${fmtOdds(b.kelly[1])} · ${fmtOdds(b.kelly[2])}` : "—"}</td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>`
          : ""
      }

      <div class="surface-tile">
        <div class="tile-kicker" style="margin-bottom:8px">初盤 → 即時逐次變水時間軸明細</div>
        <div class="data-table-wrap tabular">
          <table class="data-table">
            <thead>
              <tr>
                <th>更新時間</th>
                <th>階段</th>
                <th>${series.is3Way ? "主勝" : series.labels[0]}</th>
                <th>${series.is3Way ? "和局" : "盤口"}</th>
                <th>${series.is3Way ? "客勝" : series.labels[1]}</th>
              </tr>
            </thead>
            <tbody>
              ${tickRows
                .map((r) => {
                  const v1 = r.home ?? r.a;
                  const vm = r.draw ?? r.mid;
                  const v2 = r.away ?? r.b;
                  return `
                    <tr>
                      <td>${esc(r.time)}</td>
                      <td><span class="res-tag ${r.stage === "初盤" ? "res-draw" : "res-win"}">${esc(r.stage || "變水")}</span></td>
                      <td><strong>${fmtOdds(v1)}</strong></td>
                      <td>${series.is3Way ? fmtOdds(vm) : esc(vm ?? "—")}</td>
                      <td><strong>${fmtOdds(v2)}</strong></td>
                    </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  }

  function wireOddsTabControls(m, det) {
    document.querySelectorAll("[data-chart-mkt]").forEach((btn) => {
      btn.onclick = () => {
        state.oddsChartMarket = btn.dataset.chartMkt;
        state.chartHoverIndex = -1;
        renderInspector();
      };
    });
    document.querySelectorAll("[data-odds-bk]").forEach((btn) => {
      btn.onclick = () => {
        state.oddsBookmakerKey = btn.dataset.oddsBk;
        state.chartHoverIndex = -1;
        renderInspector();
      };
    });

    const canvas = document.getElementById("odds-trend-canvas");
    if (!canvas) return;
    canvas.onmousemove = (ev) => {
      const rect = canvas.getBoundingClientRect();
      const x = ev.clientX - rect.left;
      const pts = state.chartPointsMeta || [];
      if (!pts.length) return;
      let bestIdx = 0;
      let bestDist = Infinity;
      pts.forEach((p, idx) => {
        const d = Math.abs(p.x - x);
        if (d < bestDist) {
          bestDist = d;
          bestIdx = idx;
        }
      });
      if (state.chartHoverIndex !== bestIdx) {
        state.chartHoverIndex = bestIdx;
        drawOddsCanvas(m, det);
      }
    };
    canvas.onmouseleave = () => {
      state.chartHoverIndex = -1;
      drawOddsCanvas(m, det);
    };
  }

  function drawOddsCanvas(m, det) {
    const canvas = document.getElementById("odds-trend-canvas");
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 20) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = canvas.getContext("2d");
    ctx.scale(dpr, dpr);

    const w = rect.width;
    const h = rect.height;
    ctx.clearRect(0, 0, w, h);

    const styles = getComputedStyle(document.documentElement);
    const colText = styles.getPropertyValue("--text-tertiary").trim() || "#94a3b8";
    const colGrid = styles.getPropertyValue("--divider").trim() || "rgba(255,255,255,0.08)";
    const colA = styles.getPropertyValue("--accent-cyan").trim() || "#38bdf8";
    const colB = styles.getPropertyValue("--accent-hkjc").trim() || "#22c55e";
    const colMid = styles.getPropertyValue("--accent-gold").trim() || "#f59e0b";

    const series = getActiveChartSeries(m, det);
    const pts = series.points || [];
    if (pts.length < 1) {
      ctx.fillStyle = colText;
      ctx.font = "12px -apple-system, sans-serif";
      ctx.fillText("此盤口暫無變水曲線數據", w / 2 - 65, h / 2);
      return;
    }

    const plotPts = pts.length === 1 ? [pts[0], { ...pts[0], time: "即時" }] : pts;
    const vals = [];
    plotPts.forEach((p) => {
      if (p.a != null) vals.push(Number(p.a));
      if (p.b != null) vals.push(Number(p.b));
      if (series.is3Way && p.mid != null) vals.push(Number(p.mid));
    });

    let minV = Math.min(...vals);
    let maxV = Math.max(...vals);
    const padV = Math.max(0.04, (maxV - minV) * 0.18);
    minV -= padV;
    maxV += padV;

    const padL = 44, padR = 16, padT = 18, padB = 26;
    const pw = w - padL - padR;
    const ph = h - padT - padB;

    const xAt = (i) => padL + (i / (plotPts.length - 1)) * pw;
    const yAt = (v) => padT + (1 - (Number(v) - minV) / (maxV - minV)) * ph;

    // Horizontal reference lines
    ctx.strokeStyle = colGrid;
    ctx.lineWidth = 1;
    ctx.font = "11px -apple-system, sans-serif";
    ctx.fillStyle = colText;
    for (let g = 0; g <= 3; g++) {
      const gy = padT + (g / 3) * ph;
      const gv = maxV - (g / 3) * (maxV - minV);
      ctx.beginPath();
      ctx.moveTo(padL, gy);
      ctx.lineTo(w - padR, gy);
      ctx.stroke();
      ctx.fillText(gv.toFixed(2), 4, gy + 3.5);
    }

    // Time labels (Opening -> Mid -> Live)
    ctx.fillText(plotPts[0].time, padL, h - 6);
    const lastLbl = plotPts[plotPts.length - 1].time;
    ctx.fillText(lastLbl, w - padR - ctx.measureText(lastLbl).width, h - 6);

    function strokeCurve(getter, color) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.3;
      ctx.beginPath();
      plotPts.forEach((p, idx) => {
        const px = xAt(idx);
        const py = yAt(getter(p));
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();

      plotPts.forEach((p, idx) => {
        if (idx === 0 || idx === plotPts.length - 1 || plotPts.length <= 14) {
          ctx.fillStyle = color;
          ctx.beginPath();
          ctx.arc(xAt(idx), yAt(getter(p)), 3, 0, Math.PI * 2);
          ctx.fill();
        }
      });
    }

    strokeCurve((p) => p.a, colA);
    if (series.is3Way) strokeCurve((p) => p.mid, colMid);
    strokeCurve((p) => p.b, colB);

    state.chartPointsMeta = plotPts.map((p, idx) => ({ x: xAt(idx), p }));

    // Hover crosshair & readout
    const hi = state.chartHoverIndex >= 0 && state.chartHoverIndex < plotPts.length
      ? state.chartHoverIndex
      : plotPts.length - 1;
    const hp = plotPts[hi];
    if (state.chartHoverIndex >= 0) {
      const hx = xAt(hi);
      ctx.strokeStyle = colText;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(hx, padT);
      ctx.lineTo(hx, padT + ph);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    const readout = document.getElementById("chart-hover-readout");
    if (readout && hp) {
      readout.textContent = series.is3Way
        ? `${hp.time} [${hp.stage || "即時"}] 主 ${fmtOdds(hp.a)} · 和 ${fmtOdds(hp.mid)} · 客 ${fmtOdds(hp.b)}`
        : `${hp.time} [${hp.stage || "即時"}] ${series.labels[0]} ${fmtOdds(hp.a)} · 盤口 ${hp.mid ?? "—"} · ${series.labels[1]} ${fmtOdds(hp.b)}`;
    }
  }

  // --- TAB 3: SCRAPED TITAN007 H2H & RECENT 10 PANLU ---
  function renderPanluTable(rows) {
    if (!rows || !rows.length) {
      return `<div style="color:var(--text-tertiary);font-size:12px;padding:10px 0">球探暫無此項歷史對賽紀錄。</div>`;
    }
    const wdlCls = { "勝": "res-win", "和": "res-draw", "負": "res-loss" };
    const panCls = { "贏": "res-win", "走": "res-draw", "輸": "res-loss" };
    const ouCls = { "大": "res-win", "走": "res-draw", "細": "res-loss" };

    return `
      <div class="data-table-wrap tabular">
        <table class="data-table">
          <thead>
            <tr>
              <th>日期</th>
              <th>賽事</th>
              <th>主隊</th>
              <th>比分 (半)</th>
              <th>客隊</th>
              <th>讓球盤</th>
              <th>賽果</th>
              <th>盤路</th>
              <th>大細</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map(
                (r) => `
              <tr>
                <td>${esc(r.date.split(" ")[0])}</td>
                <td>${esc(r.league)}</td>
                <td>${esc(r.home)}</td>
                <td><strong>${esc(r.score)}</strong> <span style="color:var(--text-tertiary)">(${esc(r.ht_score)})</span></td>
                <td>${esc(r.away)}</td>
                <td>${esc(r.line_cn)}</td>
                <td><span class="res-tag ${wdlCls[r.wdl] || "res-draw"}">${esc(r.wdl)}</span></td>
                <td><span class="res-tag ${panCls[r.pan_res] || "res-draw"}">${esc(r.pan_res)}</span></td>
                <td><span class="res-tag ${ouCls[r.ou_res] || "res-draw"}">${esc(r.ou_res)}</span></td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  function renderTabPanlu(m, det) {
    if (!det || !det.panlu) {
      return `<div class="surface-tile" style="color:var(--text-tertiary)">正在從球探體育爬取雙方近10場戰績與盤路走勢…</div>`;
    }
    const pl = det.panlu;
    const hs = pl.home_summary || {};
    const as = pl.away_summary || {};

    return `
      <div class="two-col-grid tabular">
        <div class="surface-tile">
          <div class="tile-kicker">${esc(m.home_hk)} · 近 ${hs.count || 0} 場盤路統計</div>
          <div class="tile-main" style="color:var(--accent-cyan)">勝率 ${hs.win_rate ?? 0}% · 贏盤率 ${hs.cover_rate ?? 0}%</div>
          <div class="tile-sub">${hs.wins || 0}勝 ${hs.draws || 0}和 ${hs.losses || 0}負 · 大球率 ${hs.over_rate ?? 0}% · 場均 ${hs.avg_gf ?? 0}入 / ${hs.avg_ga ?? 0}失</div>
        </div>
        <div class="surface-tile">
          <div class="tile-kicker">${esc(m.away_hk)} · 近 ${as.count || 0} 場盤路統計</div>
          <div class="tile-main" style="color:var(--accent-hkjc)">勝率 ${as.win_rate ?? 0}% · 贏盤率 ${as.cover_rate ?? 0}%</div>
          <div class="tile-sub">${as.wins || 0}勝 ${as.draws || 0}和 ${as.losses || 0}負 · 大球率 ${as.over_rate ?? 0}% · 場均 ${as.avg_gf ?? 0}入 / ${as.avg_ga ?? 0}失</div>
        </div>
      </div>

      <div class="surface-tile">
        <div class="tile-kicker" style="margin-bottom:8px">雙方歷史對賽往績 (H2H)</div>
        ${renderPanluTable(pl.h2h)}
      </div>

      <div class="surface-tile">
        <div class="tile-kicker" style="margin-bottom:8px">${esc(m.home_hk)} — 近期戰績與亞盤贏輸盤路</div>
        ${renderPanluTable(pl.home_recent)}
      </div>

      <div class="surface-tile">
        <div class="tile-kicker" style="margin-bottom:8px">${esc(m.away_hk)} — 近期戰績與亞盤贏輸盤路</div>
        ${renderPanluTable(pl.away_recent)}
      </div>`;
  }

  // --- TAB 4: SCRAPED 2D TACTICAL PITCH LINEUP, MARKET VALUE & INJURIES ---
  function renderTabLineup(m, det) {
    if (!det || !det.lineup) {
      return `<div class="surface-tile" style="color:var(--text-tertiary)">正在從球探體育爬取首發/預計陣容、球員身價與傷停名單…</div>`;
    }
    const lu = det.lineup;
    const inj = det.injuries || { home: [], away: [] };
    const hasPitch = (lu.home_rows && lu.home_rows.length) || (lu.away_rows && lu.away_rows.length);

    function renderPitchRows(rows, sideClass, teamLabel) {
      return rows
        .map(
          (row) => `
          <div class="pitch-row">
            ${row
              .map((p) => {
                const payload = encodeURIComponent(JSON.stringify({ ...p, team: teamLabel }));
                return `
                  <div class="player-node" data-player-json="${payload}">
                    <div class="shirt-dot ${sideClass} tabular">
                      ${esc(p.number || "•")}
                      ${p.is_captain ? `<span class="cap-mark">C</span>` : ""}
                    </div>
                    <span class="player-lbl">${esc(p.name)}</span>
                    ${p.value_wan_eur ? `<span class="player-val-tag tabular">€${(p.value_wan_eur / 100).toFixed(1)}M</span>` : ""}
                  </div>`;
              })
              .join("")}
          </div>`
        )
        .join("");
    }

    const pitchHtml = hasPitch
      ? `
        <div class="tactical-pitch">
          <div style="display:flex;justify-content:space-between;font-size:11.5px;color:#e2e8f0;font-weight:700">
            <span>${esc(m.home_hk)} ${lu.home_formation ? `(${esc(lu.home_formation)})` : ""} ${lu.home_coach ? `· 主帥 ${esc(lu.home_coach)}` : ""}</span>
            <span>${esc(lu.title || "預計陣容")}（點擊球員睇身高/身價）</span>
          </div>
          <div class="pitch-half">
            ${renderPitchRows(lu.home_rows || [], "shirt-home", m.home_hk)}
          </div>
          <div class="pitch-midline"></div>
          <div class="pitch-half">
            ${renderPitchRows(lu.away_rows || [], "shirt-away", m.away_hk)}
          </div>
          <div style="display:flex;justify-content:space-between;font-size:11.5px;color:#e2e8f0;font-weight:700">
            <span>${esc(m.away_hk)} ${lu.away_formation ? `(${esc(lu.away_formation)})` : ""} ${lu.away_coach ? `· 主帥 ${esc(lu.away_coach)}` : ""}</span>
            <span class="tabular">總身價 €${(lu.away_value_wan_eur / 100).toFixed(1)}M</span>
          </div>
        </div>`
      : `<div class="surface-tile" style="color:var(--text-tertiary)">球探體育暫未公佈本場首發/預計陣容圖（通常於賽前 24 小時至臨場 1 小時更新）。</div>`;

    return `
      ${
        lu.home_value_wan_eur || lu.away_value_wan_eur
          ? `
        <div class="surface-tile tabular">
          <div style="display:flex;justify-content:space-between;font-size:12px;font-weight:700;margin-bottom:6px">
            <span style="color:var(--accent-cyan)">${esc(m.home_hk)} 首發身價 €${(lu.home_value_wan_eur / 100).toFixed(2)}M</span>
            <span style="color:var(--accent-hkjc)">${esc(m.away_hk)} 首發身價 €${(lu.away_value_wan_eur / 100).toFixed(2)}M</span>
          </div>
          <div class="prob-track">
            <div class="prob-seg-home" style="width:${Math.round((lu.home_value_wan_eur * 100) / Math.max(1, lu.home_value_wan_eur + lu.away_value_wan_eur))}%"></div>
            <div class="prob-seg-away" style="flex:1"></div>
          </div>
        </div>`
          : ""
      }

      ${pitchHtml}

      <div class="two-col-grid">
        <div class="surface-tile">
          <div class="tile-kicker" style="margin-bottom:6px">${esc(m.home_hk)} · 傷停與禁賽 (${(inj.home || []).length})</div>
          ${
            (inj.home || []).length
              ? inj.home
                  .map(
                    (p) => `
                  <div class="injury-row tabular">
                    <span>${p.number ? `#${esc(p.number)} ` : ""}<strong>${esc(p.name)}</strong></span>
                    <span class="injury-reason">${esc(p.reason || "傷停")}</span>
                  </div>`
                  )
                  .join("")
              : `<div style="font-size:12px;color:var(--text-tertiary)">陣容齊整，暫無傷停報告</div>`
          }
        </div>

        <div class="surface-tile">
          <div class="tile-kicker" style="margin-bottom:6px">${esc(m.away_hk)} · 傷停與禁賽 (${(inj.away || []).length})</div>
          ${
            (inj.away || []).length
              ? inj.away
                  .map(
                    (p) => `
                  <div class="injury-row tabular">
                    <span>${p.number ? `#${esc(p.number)} ` : ""}<strong>${esc(p.name)}</strong></span>
                    <span class="injury-reason">${esc(p.reason || "傷停")}</span>
                  </div>`
                  )
                  .join("")
              : `<div style="font-size:12px;color:var(--text-tertiary)">陣容齊整，暫無傷停報告</div>`
          }
        </div>
      </div>

      ${
        (lu.home_subs && lu.home_subs.length) || (lu.away_subs && lu.away_subs.length)
          ? `
        <div class="two-col-grid">
          <div class="surface-tile">
            <div class="tile-kicker" style="margin-bottom:5px">${esc(m.home_hk)} 後備名單</div>
            <div style="font-size:12px;color:var(--text-secondary);line-height:1.6">
              ${(lu.home_subs || []).map((s) => `${s.number ? `#${esc(s.number)}` : ""}${esc(s.name)}`).join(" · ") || "—"}
            </div>
          </div>
          <div class="surface-tile">
            <div class="tile-kicker" style="margin-bottom:5px">${esc(m.away_hk)} 後備名單</div>
            <div style="font-size:12px;color:var(--text-secondary);line-height:1.6">
              ${(lu.away_subs || []).map((s) => `${s.number ? `#${esc(s.number)}` : ""}${esc(s.name)}`).join(" · ") || "—"}
            </div>
          </div>
        </div>`
          : ""
      }`;
  }

  function wirePlayerPopovers() {
    const backdrop = document.getElementById("player-popover-backdrop");
    const card = document.getElementById("player-popover-card");
    if (!backdrop || !card) return;

    document.querySelectorAll("[data-player-json]").forEach((node) => {
      node.onclick = () => {
        try {
          const p = JSON.parse(decodeURIComponent(node.dataset.playerJson));
          card.innerHTML = `
            <div style="display:flex;justify-content:space-between;align-items:start;margin-bottom:10px">
              <div>
                <div class="tile-kicker">${esc(p.team)} · ${p.number ? `#${esc(p.number)}` : "首發球員"} ${p.is_captain ? "· 隊長 (C)" : ""}</div>
                <div style="font-size:18px;font-weight:800;margin-top:2px">${esc(p.full_name || p.name)}</div>
              </div>
              <button type="button" class="icon-pill-btn" id="btn-close-player-pop" style="height:28px;padding:0 10px">✕</button>
            </div>
            <div class="two-col-grid tabular" style="margin-top:8px">
              <div class="surface-tile">
                <div class="tile-kicker">預估身價</div>
                <div class="tile-main">${p.value_wan_eur ? `€${(p.value_wan_eur / 100).toFixed(2)}M` : "未標註"}</div>
                <div class="tile-sub">${p.value_wan_eur ? `${p.value_wan_eur} 萬歐元` : ""}</div>
              </div>
              <div class="surface-tile">
                <div class="tile-kicker">身高 / 國籍</div>
                <div class="tile-main">${p.height_cm ? `${p.height_cm} cm` : "—"}</div>
                <div class="tile-sub">${esc(p.nationality || "—")}</div>
              </div>
            </div>
            ${p.birthday ? `<div style="font-size:11.5px;color:var(--text-tertiary);margin-top:10px">出生日期：${esc(p.birthday)}</div>` : ""}`;
          backdrop.hidden = false;
          const closeBtn = document.getElementById("btn-close-player-pop");
          if (closeBtn) closeBtn.onclick = () => { backdrop.hidden = true; };
        } catch (_e) {}
      };
    });
  }

  // --- TAB 5: TECHNICAL STATS & CORNER HANDICAP / O-U ---
  function renderTabTech(m, det) {
    const rows = det?.tech_stats?.rows || [];
    const cn = m.corners_odds;

    const cornerHtml = cn
      ? `
        <div class="two-col-grid tabular">
          <div class="surface-tile">
            <div class="tile-kicker">球探角球讓球盤（初盤 → 即時）</div>
            <div class="tile-main">
              ${cn.ah_live ? `讓 ${cn.ah_live[1]} 角 · 主 ${fmtOdds(cn.ah_live[0])} / 客 ${fmtOdds(cn.ah_live[2])}` : "—"}
            </div>
            <div class="tile-sub">
              ${cn.ah_open ? `初盤：讓 ${cn.ah_open[1]} 角 (${fmtOdds(cn.ah_open[0])} / ${fmtOdds(cn.ah_open[2])})` : ""}
            </div>
          </div>
          <div class="surface-tile">
            <div class="tile-kicker">球探角球大小盤（初盤 → 即時）</div>
            <div class="tile-main">
              ${cn.ou_live ? `${cn.ou_live[1]} 角 · 大 ${fmtOdds(cn.ou_live[0])} / 細 ${fmtOdds(cn.ou_live[2])}` : "—"}
            </div>
            <div class="tile-sub">
              ${cn.ou_open ? `初盤：${cn.ou_open[1]} 角 (${fmtOdds(cn.ou_open[0])} / ${fmtOdds(cn.ou_open[2])})` : ""}
            </div>
          </div>
        </div>`
      : "";

    const statsHtml = rows.length
      ? rows
          .map((r) => {
            const hv = Number((state.techWindow === "3" ? r.home_3 : r.home_10) ?? 0);
            const av = Number((state.techWindow === "3" ? r.away_3 : r.away_10) ?? 0);
            const maxV = Math.max(hv, av, 1);
            const hPct = Math.round((hv / maxV) * 100);
            const aPct = Math.round((av / maxV) * 100);
            return `
              <div class="stat-compare-row tabular">
                <div class="stat-compare-hdr">
                  <span style="color:var(--accent-cyan)">${hv}</span>
                  <span style="color:var(--text-secondary)">場均${esc(r.label)}</span>
                  <span style="color:var(--accent-hkjc)">${av}</span>
                </div>
                <div class="stat-dual-bar">
                  <div class="bar-half-left"><div class="bar-fill-home" style="width:${hPct}%"></div></div>
                  <div class="bar-half-right"><div class="bar-fill-away" style="width:${aPct}%"></div></div>
                </div>
              </div>`;
          })
          .join("")
      : `<div style="color:var(--text-tertiary);font-size:12px;padding:8px 0">此賽事暫無近10場技統均值紀錄。</div>`;

    return `
      ${cornerHtml}
      <div class="surface-tile">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <span class="tile-kicker">球探技統攻防數據對比（${esc(m.home_hk)} vs ${esc(m.away_hk)}）</span>
          <div class="segmented-capsule">
            <button type="button" class="seg-btn ${state.techWindow === "10" ? "is-active" : ""}" data-tech-win="10" style="padding:4px 10px;font-size:11.5px">近10場</button>
            <button type="button" class="seg-btn ${state.techWindow === "3" ? "is-active" : ""}" data-tech-win="3" style="padding:4px 10px;font-size:11.5px">近3場</button>
          </div>
        </div>
        ${statsHtml}
      </div>`;
  }

  function wireTechControls() {
    document.querySelectorAll("[data-tech-win]").forEach((btn) => {
      btn.onclick = () => {
        state.techWindow = btn.dataset.techWin;
        renderInspector();
      };
    });
  }

  // -------------------------------------------------------------------------
  // GLOBAL EVENT DELEGATION & INITIALIZATION
  // -------------------------------------------------------------------------
  function bindGlobalEvents() {
    // Primary mode switcher
    document.querySelectorAll("[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mode = btn.dataset.mode;
        document.querySelectorAll("[data-mode]").forEach((b) => b.classList.toggle("is-active", b === btn));
        renderSubfilters();
        renderMatchStream();
      });
    });

    // Subfilter delegation
    const subWrap = document.getElementById("subfilter-chips");
    if (subWrap) {
      subWrap.addEventListener("click", (ev) => {
        const chip = ev.target.closest("button");
        if (!chip) return;
        if (chip.dataset.hkjcSub) state.hkjcSub = chip.dataset.hkjcSub;
        if (chip.dataset.eliteSub) state.eliteSub = chip.dataset.eliteSub;
        if (chip.dataset.outerStatus) state.outerStatus = chip.dataset.outerStatus;
        if (chip.dataset.outerLeague) state.outerLeague = chip.dataset.outerLeague;
        renderSubfilters();
        renderMatchStream();
      });
    }

    // Search input
    const searchIn = document.getElementById("match-search-input");
    if (searchIn) {
      searchIn.addEventListener("input", () => {
        state.searchQuery = searchIn.value || "";
        renderMatchStream();
      });
    }

    // Light / Dark Liquid Glass theme toggle
    const themeBtn = document.getElementById("btn-theme-toggle");
    if (themeBtn) {
      themeBtn.addEventListener("click", () => {
        const root = document.documentElement;
        const next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
        root.setAttribute("data-theme", next);
        const lbl = document.getElementById("theme-icon-label");
        if (lbl) lbl.textContent = next === "light" ? "深色" : "淺色";
        if (state.inspectorTab === "odds") {
          const m = getSelectedMatch();
          if (m) drawOddsCanvas(m, state.detailsCache[m.id]);
        }
      });
    }

    // Match row selection
    const listEl = document.getElementById("match-list-container");
    if (listEl) {
      listEl.addEventListener("click", (ev) => {
        const row = ev.target.closest(".match-row");
        if (!row) return;
        const mid = row.dataset.matchId;
        state.selectedMatchId = mid;
        state.chartHoverIndex = -1;
        document.body.classList.add("mobile-detail-open");
        renderMatchStream();
        ensureMatchDetail(mid, false);
      });
    }

    // Live ticker jump
    const tickerEl = document.getElementById("ticker-items-container");
    if (tickerEl) {
      tickerEl.addEventListener("click", (ev) => {
        const item = ev.target.closest("[data-jump-match]");
        if (!item) return;
        const mid = item.dataset.jumpMatch;
        state.selectedMatchId = mid;
        state.inspectorTab = "odds";
        document.body.classList.add("mobile-detail-open");
        renderMatchStream();
        ensureMatchDetail(mid, false);
      });
    }

    // Inspector tabs
    document.querySelectorAll(".insp-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.inspectorTab = btn.dataset.tab;
        renderInspector();
      });
    });

    // Mobile back
    const backBtn = document.getElementById("btn-mobile-back");
    if (backBtn) {
      backBtn.addEventListener("click", () => {
        document.body.classList.remove("mobile-detail-open");
      });
    }

    // Close player modal on backdrop tap
    const backdrop = document.getElementById("player-popover-backdrop");
    if (backdrop) {
      backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) backdrop.hidden = true;
      });
    }

    window.addEventListener("resize", () => {
      if (state.inspectorTab === "odds") {
        const m = getSelectedMatch();
        if (m) drawOddsCanvas(m, state.detailsCache[m.id]);
      }
    });
  }

  bindGlobalEvents();
  loadOverview();
  connectLiveStream();
})();
