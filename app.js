/* ==========================================================================
   球探預測 Pro — iOS 2026 Spatial Glass Frontend Controller (app.js)
   Real-time Titan007 + HKJC match stream, continuous Opening->Live water chart,
   HKJC sub-classifications, panlu H2H/form, 2D tactical pitch & quantitative AI.
   ========================================================================== */

(function () {
  "use strict";

  const APP_VERSION = "2.3.2";
  const APP_BUILD = "20261230.7";

  function useHkjcNaming() {
    return state.mode === "hkjc" || (state.mode === "elite" && state.eliteSub === "hkjc_only");
  }

  function teamName(m, side) {
    if (!m) return "";
    const hk = side === "home" ? m.home_hk : m.away_hk;
    const cn = side === "home" ? m.home_cn : m.away_cn;
    return useHkjcNaming() ? (hk || cn || "") : (cn || hk || "");
  }

  function teamAltAlias(m, side) {
    if (!m) return "";
    const hk = side === "home" ? (m.home_hk || "") : (m.away_hk || "");
    const cn = side === "home" ? (m.home_cn || "") : (m.away_cn || "");
    if (!hk || !cn || hk === cn) return "";
    if (useHkjcNaming()) return `外圍：${cn}`;
    return m.is_hkjc ? `馬會：${hk}` : "";
  }

  function leagueName(m) {
    if (!m) return "";
    return useHkjcNaming() ? (m.league_hk || m.league_cn || "") : (m.league_cn || m.league_hk || "");
  }

  function leagueDisplayFromObj(lg) {
    if (!lg) return "";
    return useHkjcNaming() ? (lg.name || lg.name_cn || "") : (lg.name_cn || lg.name || "");
  }

  function localizePredText(text, m) {
    let out = String(text || "");
    if (!m || !out || useHkjcNaming()) return out;
    if (m.home_hk && m.home_cn && m.home_hk !== m.home_cn) {
      out = out.split(m.home_hk).join(m.home_cn);
    }
    if (m.away_hk && m.away_cn && m.away_hk !== m.away_cn) {
      out = out.split(m.away_hk).join(m.away_cn);
    }
    return out;
  }

  function getApiBase() {
    try {
      const sp = new URLSearchParams(window.location.search);
      const qApi = sp.get("api");
      if (qApi) {
        const clean = qApi.replace(/\/+$/, "");
        localStorage.setItem("yuce_api_base", clean);
        return clean;
      }
      return (localStorage.getItem("yuce_api_base") || "").replace(/\/+$/, "");
    } catch (_e) {
      return "";
    }
  }

  function apiUrl(path) {
    const base = getApiBase();
    return base ? `${base}${path}` : path;
  }

  const state = {
    liveApiAvailable: false,
    overview: null,
    detailsCache: {},
    loadingDetailId: null,
    flashingIds: new Set(),

    mode: "outer",           // 'outer' | 'hkjc' | 'elite'
    outerStatus: "all",      // 'all' | 'live' | 'upcoming' | 'finished'
    outerLeague: "all",
    leagueSearchQuery: "",
    leagueHkjcOnly: false,
    hkjcSub: "all",          // 'all' | 'focus' | 'elite' | 'sharp' | 'goals' | 'live_soon'
    eliteSub: "all",         // 'all' | 'hkjc_only' | 'ah_top' | 'ou_top'
    searchQuery: "",

    selectedMatchId: null,
    inspectorTab: "predict", // 'predict' | 'odds' | 'panlu' | 'lineup' | 'tech'
    oddsChartMarket: "xq0",  // 'xq0'(讓球) | 'xq1'(總進球) | 'eu'(勝平負) | 'xq2'(角球讓) | 'xq3'(角球大)
    xinqiuIsHalf: 0,         // 0=全場 | 1=半場
    xinqiuCache: {},         // `${mid}_${kind}_${half}` -> companies payload
    xinqiuDetailCache: {},   // `${mid}_${kind}_${half}_${oddsId}` -> ticks[]
    xinqiuSelectedOddsId: "",
    xinqiuLoading: false,
    oddsBookmakerKey: "hkjc",
    showAllBookmakers: false,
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
  // LIVE SNAPSHOT MODE (實盤快照模式 · 無背景爬蟲 · 一鍵手動更新全部資料)
  // -------------------------------------------------------------------------
  let isUpdatingSnapshot = false;
  let toastTimer = null;

  function showSnapshotToast(msg) {
    const el = document.getElementById("snapshot-toast");
    if (!el) return;
    el.textContent = msg;
    el.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 3200);
  }

  function setSnapshotButtonsBusy(busy) {
    ["btn-update-snapshot", "btn-mobile-update-snapshot", "btn-hero-update-snapshot"].forEach((id) => {
      const btn = document.getElementById(id);
      if (btn) btn.classList.toggle("is-updating", busy);
    });
    const lbl = document.getElementById("snapshot-btn-label");
    if (lbl) lbl.textContent = busy ? "更新中…" : "更新快照";
  }

  function applySnapshotPayload(snap, highlightChanges = false) {
    if (!snap || !snap.overview) return false;
    const prevById = new Map();
    if (highlightChanges && state.overview && Array.isArray(state.overview.matches)) {
      state.overview.matches.forEach((m) => prevById.set(m.id, m));
    }

    state.liveApiAvailable = false;
    state.detailsCache = Object.assign({}, snap.details || {});
    state.xinqiuCache = {};
    state.xinqiuDetailCache = {};

    const snapXq = snap.xinqiu || {};
    Object.keys(snapXq).forEach((mid) => {
      Object.keys(snapXq[mid]).forEach((k) => {
        const payload = snapXq[mid][k];
        state.xinqiuCache[`${mid}_${k}`] = payload;
        if (payload.all_details) {
          Object.keys(payload.all_details).forEach((oid) => {
            state.xinqiuDetailCache[`${mid}_${k}_${oid}`] = payload.all_details[oid];
          });
        } else if (payload.default_odds_id && payload.default_ticks) {
          state.xinqiuDetailCache[`${mid}_${k}_${payload.default_odds_id}`] = payload.default_ticks;
        }
      });
    });

    if (highlightChanges && prevById.size > 0) {
      let changedCount = 0;
      (snap.overview.matches || []).forEach((m) => {
        const old = prevById.get(m.id);
        if (!old) return;
        const oAh = old.odds?.ah || {};
        const nAh = m.odds?.ah || {};
        if (
          oAh.live_home !== nAh.live_home ||
          oAh.live_line !== nAh.live_line ||
          old.home_score !== m.home_score ||
          old.away_score !== m.away_score
        ) {
          state.flashingIds.add(m.id);
          changedCount += 1;
        }
      });
      if (changedCount > 0) {
        setTimeout(() => {
          state.flashingIds.clear();
          renderMatchStream();
        }, 1800);
      }
    }

    applyOverviewData(snap.overview);
    return true;
  }

  function loadInitialSnapshot() {
    if (window.__YUCE_SNAPSHOT__ && window.__YUCE_SNAPSHOT__.overview) {
      applySnapshotPayload(window.__YUCE_SNAPSHOT__, false);
      return;
    }
    refreshLiveSnapshot(false);
  }

  async function fetchFreshSnapshotJs() {
    const res = await fetch(`./live_snapshot.js?t=${Date.now()}`, { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const txt = await res.text();
    const eqIdx = txt.indexOf("=");
    if (eqIdx < 0) throw new Error("Invalid snapshot format");
    const jsonStr = txt.slice(eqIdx + 1).trim().replace(/;\s*$/, "");
    const snap = JSON.parse(jsonStr);
    window.__YUCE_SNAPSHOT__ = snap;
    return snap;
  }

  async function refreshLiveSnapshot(showFeedback = true) {
    if (isUpdatingSnapshot) return;
    isUpdatingSnapshot = true;
    setSnapshotButtonsBusy(true);

    let updatedSnap = null;
    let sourceLabel = "實盤快照";

    try {
      // 1. If a snapshot server is reachable (local or custom API), request an on-demand fresh export
      try {
        const res = await fetch(apiUrl("/api/snapshot-refresh"), {
          method: "POST",
          cache: "no-store",
        });
        if (res.ok) {
          const data = await res.json();
          if (data && data.overview) {
            updatedSnap = data;
            window.__YUCE_SNAPSHOT__ = data;
            sourceLabel = "即時重整實盤快照";
          }
        }
      } catch (_apiErr) {}

      // 2. Fallback: fetch the latest live_snapshot.js from GitHub Pages / static host with cache busting
      if (!updatedSnap) {
        updatedSnap = await fetchFreshSnapshotJs();
        sourceLabel = "最新實盤快照";
      }

      applySnapshotPayload(updatedSnap, true);
      if (showFeedback) {
        const total = updatedSnap.overview?.counts?.total_outer || 0;
        const hkjc = updatedSnap.overview?.counts?.hkjc_total || 0;
        const ts = updatedSnap.overview?.updated_at || "";
        showSnapshotToast(`已更新${sourceLabel} · 共 ${total} 場（馬會 ${hkjc} 場）· ${ts}`);
      }
    } catch (_err) {
      if (window.__YUCE_SNAPSHOT__ && window.__YUCE_SNAPSHOT__.overview) {
        applySnapshotPayload(window.__YUCE_SNAPSHOT__, false);
      }
      if (showFeedback) {
        showSnapshotToast("已重新載入當前實盤快照資料");
      }
    } finally {
      isUpdatingSnapshot = false;
      setSnapshotButtonsBusy(false);
    }
  }

  function applyOverviewData(data) {
    state.overview = data;
    const statusLbl = document.getElementById("sync-status-label");
    if (statusLbl) {
      statusLbl.textContent = `實盤快照模式 · ${data.updated_at || ""}`;
    }

    const c = data.counts || {};
    const elOuter = document.getElementById("cnt-mode-outer");
    const elHkjc = document.getElementById("cnt-mode-hkjc");
    const elElite = document.getElementById("cnt-mode-elite");
    if (elOuter) elOuter.textContent = c.total_outer || 0;
    const activeHkjcCnt = (data.matches || []).filter(
      (m) => m.is_hkjc && m.status.group !== "finished"
    ).length;
    if (elHkjc) elHkjc.textContent = activeHkjcCnt;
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
        ensureXinqiuCompanies(preferred.id, 0, state.xinqiuIsHalf, false);
      }
    }

    renderSubfilters();
    renderTicker();
    renderMatchStream();
    renderInspector();
  }

  async function ensureXinqiuCompanies(matchId, oddskind = 0, isHalf = 0, force = false) {
    if (!matchId) return;
    const cKey = `${matchId}_${oddskind}_${isHalf}`;
    if (!force && state.xinqiuCache[cKey]) {
      const cached = state.xinqiuCache[cKey];
      if (!state.xinqiuSelectedOddsId || !(cached.companies || []).some((c) => c.main_odds_id === state.xinqiuSelectedOddsId)) {
        state.xinqiuSelectedOddsId = cached.default_odds_id || (cached.companies?.[0]?.main_odds_id || "");
      }
      renderInspector();
      return;
    }
    if (!state.liveApiAvailable) {
      renderInspector();
      return;
    }
    state.xinqiuLoading = true;
    renderInspector();
    try {
      const res = await fetch(apiUrl(`/api/xinqiu/${encodeURIComponent(matchId)}?oddskind=${oddskind}&isHalf=${isHalf}`), {
        cache: "no-store",
      });
      if (res.ok) {
        const data = await res.json();
        state.xinqiuCache[cKey] = data;
        if (data.all_details) {
          Object.keys(data.all_details).forEach((oid) => {
            state.xinqiuDetailCache[`${cKey}_${oid}`] = data.all_details[oid];
          });
        } else if (data.default_odds_id && data.default_ticks) {
          state.xinqiuDetailCache[`${cKey}_${data.default_odds_id}`] = data.default_ticks;
        }
        if (!state.xinqiuSelectedOddsId || !(data.companies || []).some((c) => c.main_odds_id === state.xinqiuSelectedOddsId)) {
          state.xinqiuSelectedOddsId = data.default_odds_id || (data.companies?.[0]?.main_odds_id || "");
        }
      }
    } catch (_e) {
    } finally {
      state.xinqiuLoading = false;
      renderInspector();
    }
  }

  async function ensureXinqiuDetail(matchId, oddskind, isHalf, oddsId, force = false) {
    if (!matchId || !oddsId) return;
    const dKey = `${matchId}_${oddskind}_${isHalf}_${oddsId}`;
    state.xinqiuSelectedOddsId = oddsId;
    if (!force && state.xinqiuDetailCache[dKey]) {
      renderInspector();
      return;
    }
    if (!state.liveApiAvailable) {
      renderInspector();
      return;
    }
    state.xinqiuLoading = true;
    renderInspector();
    try {
      const res = await fetch(
        apiUrl(`/api/xinqiu-detail/${encodeURIComponent(matchId)}?oddskind=${oddskind}&oddsid=${encodeURIComponent(oddsId)}&isHalf=${isHalf}`),
        { cache: "no-store" }
      );
      if (res.ok) {
        const data = await res.json();
        state.xinqiuDetailCache[dKey] = data.ticks || [];
      }
    } catch (_e) {
    } finally {
      state.xinqiuLoading = false;
      renderInspector();
    }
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
      const res = await fetch(apiUrl(`/api/match/${encodeURIComponent(matchId)}?refresh=${forceRefresh ? "1" : "0"}`), {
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

  function applyLiveDeltaPatch(msg) {
    if (!state.overview) return;
    if (msg.updated_at) {
      state.overview.updated_at = msg.updated_at;
      const statusLbl = document.getElementById("sync-status-label");
      if (statusLbl) statusLbl.textContent = `新球體育 1 秒級實時同步 · ${msg.updated_at}`;
    }
    const patches = msg.patches || [];
    const byId = new Map(state.overview.matches.map((m, i) => [m.id, i]));
    let selectedTouched = false;
    patches.forEach((pm) => {
      const idx = byId.get(pm.id);
      if (idx !== undefined) {
        state.overview.matches[idx] = pm;
        state.flashingIds.add(pm.id);
        if (pm.id === state.selectedMatchId) selectedTouched = true;
      }
    });
    if (msg.flashes && msg.flashes.length) {
      state.overview.recent_changes = [...msg.flashes, ...(state.overview.recent_changes || [])].slice(0, 25);
    }
    renderTicker();
    renderMatchStream();
    if (selectedTouched) {
      renderInspector();
      // If currently viewing Xinqiu odds for this match, silently refresh its live tick list too!
      if (state.inspectorTab === "odds" && state.oddsChartMarket.startsWith("xq")) {
        const kind = Number(state.oddsChartMarket.slice(2));
        ensureXinqiuDetail(state.selectedMatchId, kind, state.xinqiuIsHalf, state.xinqiuSelectedOddsId, true);
      }
    }
    setTimeout(() => {
      patches.forEach((pm) => state.flashingIds.delete(pm.id));
    }, 1500);
  }

  function connectLiveStream() {
    try {
      const es = new EventSource(apiUrl("/api/stream"));
      es.onopen = () => {
        sseConnected = true;
        updateAutoCapsule(false);
      };
      es.onmessage = async (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "connected") {
            sseConnected = true;
            updateAutoCapsule(false);
          } else if (msg.type === "delta") {
            // Instant sub-second in-place live score & water patch!
            applyLiveDeltaPatch(msg);
          } else if (msg.type === "sync") {
            (msg.flashes || []).forEach((fl) => state.flashingIds.add(fl.match_id));
            await loadOverview();
            setTimeout(() => {
              state.flashingIds.clear();
            }, 1600);
          }
        } catch (_e) {}
      };
      es.onerror = () => {
        sseConnected = false;
        updateAutoCapsule(false);
      };
    } catch (_e) {}
  }

  // -------------------------------------------------------------------------
  // FILTERING & SUB-CLASSIFICATIONS (外圍全盤 vs 香港馬會專區 6大細分 vs AI重心榜)
  // -------------------------------------------------------------------------
  function getFilteredMatches() {
    const all = state.overview?.matches || [];
    const q = state.searchQuery.trim().toLowerCase();

    let list = all.filter((m) => {
      if (q) {
        const hay = `${m.home_hk} ${m.away_hk} ${m.home_cn} ${m.away_cn} ${m.home_en} ${m.away_en} ${m.league_hk} ${m.league_cn} ${m.hkjc_code}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }

      if (state.outerLeague !== "all" && m.league_hk !== state.outerLeague && m.league_cn !== state.outerLeague) return false;

      if (state.mode === "hkjc") {
        if (!m.is_hkjc) return false;
        if (state.hkjcSub === "finished") {
          return m.status.group === "finished";
        }
        // 馬會專區預設只顯示未開賽及即場滾球，不顯示已完場賽果
        if (m.status.group === "finished") return false;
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

  function buildLeaguePickerButtonHtml() {
    const leagues = state.overview?.leagues || [];
    const totalLeagues = leagues.length;
    const isChosen = state.outerLeague !== "all";
    const chosenObj = isChosen ? leagues.find((l) => l.name === state.outerLeague || l.name_cn === state.outerLeague) : null;
    const chosenLabel = chosenObj ? leagueDisplayFromObj(chosenObj) : state.outerLeague;
    const clearTag = isChosen
      ? `<span data-clear-league="1" style="margin-left:4px;opacity:.85;font-weight:800" title="清除聯賽篩選">✕</span>`
      : `<span style="opacity:.75">▾</span>`;
    return `
      <button type="button" class="filter-chip tabular ${isChosen ? "is-active" : ""}" data-open-league-picker="1">
        <span>聯賽：${isChosen ? esc(chosenLabel) : `全部 (${totalLeagues})`}</span>
        ${clearTag}
      </button>`;
  }

  function renderSubfilters() {
    const wrap = document.getElementById("subfilter-chips");
    if (!wrap || !state.overview) return;
    const c = state.overview.counts || {};
    const leagueBtn = buildLeaguePickerButtonHtml();

    if (state.mode === "hkjc") {
      const allMs = state.overview.matches || [];
      const activeHkjc = allMs.filter((m) => m.is_hkjc && m.status.group !== "finished");
      const finHkjc = allMs.filter((m) => m.is_hkjc && m.status.group === "finished");
      const hkjcTabs = [
        { id: "all", label: "全部馬會未開/滾球", cnt: activeHkjc.length },
        { id: "focus", label: "一級焦點聯賽", cnt: activeHkjc.filter((m) => (m.hkjc_tags || []).includes("focus")).length },
        { id: "elite", label: "AI 高信心重心", cnt: activeHkjc.filter((m) => (m.hkjc_tags || []).includes("elite") || (m.prediction?.confidence || 0) >= 72).length },
        { id: "sharp", label: "初→即水位異動", cnt: activeHkjc.filter((m) => (m.hkjc_tags || []).includes("sharp")).length },
        { id: "goals", label: "入球大細精選", cnt: activeHkjc.filter((m) => (m.hkjc_tags || []).includes("goals")).length },
        { id: "live_soon", label: "即場滾球 / 臨場", cnt: activeHkjc.filter((m) => (m.hkjc_tags || []).includes("live_soon") || m.status.group === "live").length },
        { id: "finished", label: "已完場賽果", cnt: finHkjc.length },
      ];
      wrap.innerHTML =
        leagueBtn +
        hkjcTabs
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
      wrap.innerHTML =
        leagueBtn +
        eliteTabs
          .map(
            (t) => `
          <button type="button" class="filter-chip ${state.eliteSub === t.id ? "is-active" : ""}" data-elite-sub="${t.id}">
            <span>${esc(t.label)}</span>
          </button>`
          )
          .join("");
      return;
    }

    // Outer full-slate mode: Searchable League Picker button + Status chips
    const stTabs = [
      { id: "all", label: `全部外圍 (${c.total_outer || 0})` },
      { id: "live", label: `即場滾球 (${c.live || 0})` },
      { id: "upcoming", label: `未開賽 (${c.upcoming || 0})` },
      { id: "finished", label: "已完場" },
    ];
    const stHtml = stTabs
      .map(
        (t) => `
        <button type="button" class="filter-chip tabular ${state.outerStatus === t.id ? "is-active" : ""}" data-outer-status="${t.id}">
          <span>${esc(t.label)}</span>
        </button>`
      )
      .join("");

    wrap.innerHTML = leagueBtn + stHtml;
  }

  function openLeaguePicker() {
    const backdrop = document.getElementById("league-picker-backdrop");
    const input = document.getElementById("league-search-input");
    if (!backdrop) return;
    state.leagueSearchQuery = "";
    if (input) input.value = "";
    renderLeaguePickerGrid();
    backdrop.hidden = false;
    if (input) setTimeout(() => input.focus(), 40);
  }

  function renderLeaguePickerGrid() {
    const grid = document.getElementById("league-picker-grid");
    const sumEl = document.getElementById("league-sheet-summary");
    const hkBtn = document.getElementById("btn-league-hkjc-only");
    if (!grid || !state.overview) return;

    if (hkBtn) hkBtn.classList.toggle("is-active", state.leagueHkjcOnly);

    const q = state.leagueSearchQuery.trim().toLowerCase();
    const allLeagues = state.overview.leagues || [];
    const filtered = allLeagues.filter((lg) => {
      if (state.leagueHkjcOnly && !lg.hkjc_count) return false;
      if (q) {
        const hay = `${lg.name || ""} ${lg.name_cn || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (sumEl) {
      sumEl.textContent = `顯示 ${filtered.length} / ${allLeagues.length} 個聯賽 · 點擊即可篩選`;
    }

    const allCard = `
      <button type="button" class="league-item-btn ${state.outerLeague === "all" ? "is-active" : ""}" data-pick-league="all">
        <span class="league-item-name">
          <span class="league-dot" style="background:var(--accent-cyan)"></span>
          <span>全部聯賽</span>
        </span>
        <span class="league-item-cnt">${state.overview.counts?.total_outer || 0} 場</span>
      </button>`;

    const itemsHtml = filtered
      .map(
        (lg) => `
        <button type="button" class="league-item-btn ${state.outerLeague === lg.name ? "is-active" : ""}" data-pick-league="${esc(lg.name)}">
          <span class="league-item-name">
            <span class="league-dot" style="background:${esc(lg.color)}"></span>
            <span>${esc(leagueDisplayFromObj(lg))}</span>
          </span>
          <span class="league-item-cnt">
            ${lg.hkjc_count ? `<span style="color:var(--accent-hkjc);font-weight:700">馬${lg.hkjc_count}</span> · ` : ""}${lg.count}
          </span>
        </button>`
      )
      .join("");

    grid.innerHTML =
      (!q ? allCard : "") +
      (itemsHtml || `<div style="grid-column:1/-1;text-align:center;padding:24px;color:var(--text-tertiary)">找不到包含「${esc(state.leagueSearchQuery)}」的聯賽</div>`);
  }

  function renderTicker() {
    const box = document.getElementById("ticker-items-container");
    if (!box || !state.overview) return;
    const changes = state.overview.recent_changes || [];

    if (changes.length > 0) {
      const byId = new Map((state.overview.matches || []).map((x) => [x.id, x]));
      box.innerHTML = changes
        .map((ch) => {
          const cls = ch.dir === "down" ? "delta-down" : "delta-up";
          const arrow = ch.dir === "down" ? "↓" : "↑";
          const mm = byId.get(ch.match_id);
          const lgLabel = mm ? leagueName(mm) : ch.league;
          const matchLabel = mm ? `${teamName(mm, "home")} vs ${teamName(mm, "away")}` : ch.match;
          return `
            <span class="ticker-item" data-jump-match="${esc(ch.match_id)}">
              <strong>[${esc(lgLabel)}]</strong>
              <span>${esc(matchLabel)}</span>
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
              <strong>[${esc(leagueName(m))}]</strong>
              <span>${esc(teamName(m, "home"))} vs ${esc(teamName(m, "away"))}</span>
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

        const dispHome = teamName(m, "home");
        const dispAway = teamName(m, "away");
        const dispLeague = leagueName(m);

        return `
          <article class="match-row ${isSel ? "is-selected" : ""} ${isFlash ? "is-flashing" : ""}" data-match-id="${esc(m.id)}">
            <div class="row-top">
              <div class="row-meta-left">
                <span class="league-tag">
                  <span class="league-dot" style="background:${esc(m.league_color)}"></span>
                  <span>${esc(dispLeague)}</span>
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
                <div class="team-crest" style="background:${teamColorPair(dispHome, m.league_color)}">${esc(teamInitials(dispHome, m.home_en))}</div>
                <div class="team-name-wrap">
                  <span class="team-name">${esc(dispHome)}</span>
                  ${m.home_rank ? `<span class="team-rank tabular">[${esc(m.home_rank)}]</span>` : ""}
                  ${m.home_red > 0 ? `<span class="card-chip red tabular">${m.home_red}</span>` : ""}
                </div>
              </div>

              ${scoreHtml}

              <div class="team-side is-away">
                <div class="team-name-wrap" style="justify-content:flex-end">
                  ${m.away_red > 0 ? `<span class="card-chip red tabular">${m.away_red}</span>` : ""}
                  ${m.away_rank ? `<span class="team-rank tabular">[${esc(m.away_rank)}]</span>` : ""}
                  <span class="team-name">${esc(dispAway)}</span>
                </div>
                <div class="team-crest" style="background:${teamColorPair(dispAway)}">${esc(teamInitials(dispAway, m.away_en))}</div>
              </div>
            </div>

            <div class="row-waters tabular">
              <div class="water-cell">
                <div class="water-lbl">
                  <span>亞盤</span>
                  <span>${ah.open_home != null ? `初${fmtOdds(ah.open_home)}` : ""}</span>
                </div>
                <div class="water-line">${esc(curAhLineCn || "未開盤")}</div>
                <div class="water-val">
                  ${curAhH != null ? `${fmtOdds(curAhH)}${deltaArrowHtml(ah.open_home, curAhH)} / ${fmtOdds(curAhA)}` : "—"}
                </div>
              </div>

              <div class="water-cell">
                <div class="water-lbl">
                  <span>大小</span>
                  <span>${ou.open_over != null ? `初${fmtOdds(ou.open_over)}` : ""}</span>
                </div>
                <div class="water-line">${esc(curOuLineCn)}</div>
                <div class="water-val">
                  ${curOuO != null ? `大 ${fmtOdds(curOuO)}${deltaArrowHtml(ou.open_over, curOuO)}` : "—"}
                </div>
              </div>

              <div class="water-cell">
                <div class="water-lbl">
                  <span>${hkjcLive ? "馬會1X2" : "外圍歐賠"}</span>
                  <span>${m.hkjc?.return_rate ? `返${m.hkjc.return_rate}%` : "1X2"}</span>
                </div>
                <div class="water-line">${hkjcLive ? "主 / 和 / 客" : "歐賠主/和/客"}</div>
                <div class="water-val is-eu">
                  ${
                    hkjcLive
                      ? `${fmtOdds(hkjcLive[0])}/${fmtOdds(hkjcLive[1])}/${fmtOdds(hkjcLive[2])}`
                      : euFallback
                      ? `${fmtOdds(euFallback[0])}/${fmtOdds(euFallback[1])}/${fmtOdds(euFallback[2])}`
                      : "待開盤"
                  }
                </div>
              </div>
            </div>

            <div class="row-verdict tabular">
              <span class="verdict-main">AI 推介：<span class="verdict-pick">${esc(localizePredText(pred.ah_pick || "—", m))}</span> · ${esc(pred.ou_pick || "—")}</span>
              <span class="verdict-xg">xG ${pred.xg_home ?? "—"} : ${pred.xg_away ?? "—"}</span>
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

    const dispHome = teamName(m, "home");
    const dispAway = teamName(m, "away");
    const dispLeague = leagueName(m);
    const homeAlias = teamAltAlias(m, "home");
    const awayAlias = teamAltAlias(m, "away");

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
              <span>${esc(dispLeague)}</span>
            </span>
            ${m.is_hkjc ? `<span class="hkjc-badge">香港馬會足智彩 ${esc(m.hkjc_code)}</span>` : `<span class="status-pill">外圍賽事 #${esc(m.id)}</span>`}
            <span class="status-pill ${isLive ? "is-live" : ""}">${esc(m.date_md)} ${esc(m.kickoff)} · ${esc(st.label)}</span>
            ${m.ht_score ? `<span>(半場 ${esc(m.ht_score)})</span>` : ""}
            ${m.home_corner != null ? `<span>角球 ${m.home_corner}-${m.away_corner}</span>` : ""}
          </div>
          <button type="button" id="btn-hero-update-snapshot" class="snapshot-update-btn tabular" style="height:28px;font-size:11px;padding:0 10px">
            <svg class="snap-spin-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 12a9 9 0 1 1-2.64-6.36"></path>
              <polyline points="21 3 21 9 15 9"></polyline>
            </svg>
            <span>更新快照</span>
          </button>
        </div>

        <div class="hero-matchup">
          <div class="hero-team">
            <div class="hero-crest" style="background:${teamColorPair(dispHome, m.league_color)}">${esc(teamInitials(dispHome, m.home_en))}</div>
            <div style="min-width:0">
              <div class="hero-team-title">${esc(dispHome)}</div>
              ${
                homeAlias || (m.home_en && m.home_en !== dispHome) || m.home_rank
                  ? `<div class="hero-team-sub">${[homeAlias, m.home_en && m.home_en !== dispHome ? m.home_en : "", m.home_rank ? `排名 #${m.home_rank}` : ""].filter(Boolean).map(esc).join(" · ")}</div>`
                  : ""
              }
            </div>
          </div>

          <div class="hero-score-center tabular">
            <div class="hero-score-num">${centerMain}</div>
            <div class="hero-xg-line">xG ${pred.xg_home ?? "—"} : ${pred.xg_away ?? "—"}</div>
          </div>

          <div class="hero-team is-away">
            <div class="hero-crest" style="background:${teamColorPair(dispAway)}">${esc(teamInitials(dispAway, m.away_en))}</div>
            <div style="min-width:0">
              <div class="hero-team-title">${esc(dispAway)}</div>
              ${
                awayAlias || (m.away_en && m.away_en !== dispAway) || m.away_rank
                  ? `<div class="hero-team-sub">${[awayAlias, m.away_rank ? `排名 #${m.away_rank}` : "", m.away_en && m.away_en !== dispAway ? m.away_en : ""].filter(Boolean).map(esc).join(" · ")}</div>`
                  : ""
              }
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

    const heroSnapBtn = document.getElementById("btn-hero-update-snapshot");
    if (heroSnapBtn) {
      heroSnapBtn.onclick = () => refreshLiveSnapshot(true);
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
          <div class="tile-main" style="color:var(--accent-cyan)">${esc(localizePredText(pred.ah_pick || "—", m))}</div>
          <div class="tile-sub">預估贏盤率 ${pred.ah_prob || 55}% · 即時盤 ${esc(ah.live_line_cn || "—")}</div>
        </div>

        <div class="surface-tile">
          <div class="tile-kicker">大小球泊松模型</div>
          <div class="tile-main" style="color:var(--accent-hkjc)">${esc(pred.ou_pick || "—")}</div>
          <div class="tile-sub">命中機率 ${pred.ou_prob || 54}% · 總期望入球 ${pred.xg_total || "—"} 球</div>
        </div>

        <div class="surface-tile">
          <div class="tile-kicker">標準盤首選 & 信心指數</div>
          <div class="tile-main" style="color:var(--accent-gold)">${esc(localizePredText(pred.verdict_1x2 || "主勝", m))} · ${pred.confidence || 68}%</div>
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
                <span>${esc(localizePredText(sig, m))}</span>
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

  // --- TAB 2: XINQIU SPORTS (新球體育) COMPLETE WATER-LEVELS & 詳細變化 ---
  function getXinqiuMarketMeta() {
    const map = {
      xq0: { kind: 0, title: "新球體育 · 讓球完整變水", labels: ["主隊水位", "客隊水位"] },
      xq1: { kind: 1, title: "新球體育 · 總進球完整變水", labels: ["大球水位", "細球水位"] },
      xq2: { kind: 2, title: "新球體育 · 角球讓球完整變水", labels: ["主角水位", "客角水位"] },
      xq3: { kind: 3, title: "新球體育 · 角球大小完整變水", labels: ["大角水位", "細角水位"] },
    };
    return map[state.oddsChartMarket] || null;
  }

  function getActiveChartSeries(m, det) {
    const xqMeta = getXinqiuMarketMeta();
    if (xqMeta) {
      const cKey = `${m.id}_${xqMeta.kind}_${state.xinqiuIsHalf}`;
      const payload = state.xinqiuCache[cKey];
      const activeOid = state.xinqiuSelectedOddsId || payload?.default_odds_id || "";
      const ticks = state.xinqiuDetailCache[`${cKey}_${activeOid}`] || payload?.default_ticks || [];
      if (ticks.length > 0) {
        let sampled = ticks;
        if (ticks.length > 40) {
          const step = (ticks.length - 1) / 39;
          sampled = [];
          for (let i = 0; i < 39; i++) sampled.push(ticks[Math.round(i * step)]);
          sampled.push(ticks[ticks.length - 1]);
        }
        return {
          title: `${xqMeta.title}（共 ${ticks.length} 次變水）`,
          labels: xqMeta.labels,
          points: sampled.map((t) => ({ time: t.time, a: t.home, mid: t.line, b: t.away, stage: t.stage })),
          rawTicks: ticks,
          is3Way: false,
        };
      }
      // Graceful fallback to overview AH/OU while loading
      const ah = m.odds?.ah || {};
      const ou = m.odds?.ou || {};
      const fb = xqMeta.kind === 1
        ? [
            { time: "初盤", a: ou.open_over, b: ou.open_under, mid: ou.open_line, stage: "初" },
            { time: "即時", a: ou.live_over ?? ou.open_over, b: ou.live_under ?? ou.open_under, mid: ou.live_line ?? ou.open_line, stage: "即" },
          ]
        : [
            { time: "初盤", a: ah.open_home, b: ah.open_away, mid: ah.open_line, stage: "初" },
            { time: "即時", a: ah.live_home ?? ah.open_home, b: ah.live_away ?? ah.open_away, mid: ah.live_line ?? ah.open_line, stage: "即" },
          ];
      return {
        title: `${xqMeta.title}（自動抓取中…）`,
        labels: xqMeta.labels,
        points: fb.filter((x) => x.a != null && x.b != null),
        rawTicks: [],
        is3Way: false,
      };
    }

    // 1X2 (勝平負) timestamped bookmaker history from 1x2d.titan007.com
    const hists = det?.eu_detail?.histories || {};
    const rawTicks = hists[state.oddsBookmakerKey] || [];
    if (rawTicks.length > 0) {
      let sampled = rawTicks;
      if (rawTicks.length > 36) {
        const step = (rawTicks.length - 1) / 35;
        sampled = [];
        for (let i = 0; i < 35; i++) sampled.push(rawTicks[Math.round(i * step)]);
        sampled.push(rawTicks[rawTicks.length - 1]);
      }
      return {
        title: `勝平負逐時水位走勢（共 ${rawTicks.length} 次變水紀錄）`,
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
      title: "勝平負初盤 → 即時走勢",
      labels: ["主勝", "和局", "客勝"],
      points: pts,
      rawTicks: [],
      is3Way: true,
    };
  }

  function stepDeltaHtml(prevVal, curVal) {
    if (prevVal == null || curVal == null) return "";
    const diff = Number(curVal) - Number(prevVal);
    if (Math.abs(diff) < 0.004) return "";
    const sign = diff > 0 ? "+" : "";
    const cls = diff < 0 ? "delta-down" : "delta-up";
    const arrow = diff < 0 ? "↓" : "↑";
    return `<span class="tick-delta ${cls}">${sign}${diff.toFixed(2)}${arrow}</span>`;
  }

  function formatXqTimeHtml(rawTime) {
    const s = String(rawTime || "").trim();
    const parts = s.split(/\s+/);
    if (parts.length >= 2) {
      return `<span class="xq-time"><small>${esc(parts[0])}</small><span>${esc(parts[1])}</span></span>`;
    }
    return `<span class="xq-time"><span>${esc(s)}</span></span>`;
  }

  function shortCompanyName(name) {
    const s = String(name || "").trim();
    if (s.includes("香港馬會")) return "香港馬會";
    const first = s.split(/\s+/)[0];
    return first || s;
  }

  function renderTabOdds(m, det) {
    const xqMeta = getXinqiuMarketMeta();
    const series = getActiveChartSeries(m, det);

    const marketBarHtml = `
      <div class="chart-toolbar">
        <div class="chip-scroll" style="flex:1">
          <button type="button" class="filter-chip ${state.oddsChartMarket === "xq0" ? "is-active" : ""}" data-chart-mkt="xq0">讓球</button>
          <button type="button" class="filter-chip ${state.oddsChartMarket === "xq1" ? "is-active" : ""}" data-chart-mkt="xq1">總進球</button>
          <button type="button" class="filter-chip ${state.oddsChartMarket === "eu" ? "is-active" : ""}" data-chart-mkt="eu">勝平負</button>
          <button type="button" class="filter-chip ${state.oddsChartMarket === "xq2" ? "is-active" : ""}" data-chart-mkt="xq2">角球讓球</button>
          <button type="button" class="filter-chip ${state.oddsChartMarket === "xq3" ? "is-active" : ""}" data-chart-mkt="xq3">角球大小</button>
        </div>
        ${
          xqMeta
            ? `
          <div class="segmented-capsule" style="flex-shrink:0">
            <button type="button" class="seg-btn ${state.xinqiuIsHalf === 0 ? "is-active" : ""}" data-xq-half="0" style="padding:4px 11px;font-size:11.5px">全場</button>
            <button type="button" class="seg-btn ${state.xinqiuIsHalf === 1 ? "is-active" : ""}" data-xq-half="1" style="padding:4px 11px;font-size:11.5px">半場</button>
          </div>`
            : ""
        }
      </div>`;

    // --- MODE A: XINQIU SPORTS SPLIT-PANE 公司 | 詳細變化 ---
    if (xqMeta) {
      const cKey = `${m.id}_${xqMeta.kind}_${state.xinqiuIsHalf}`;
      const payload = state.xinqiuCache[cKey];
      const companies = payload?.companies || [];
      const activeOid = state.xinqiuSelectedOddsId || payload?.default_odds_id || (companies[0]?.main_odds_id || "");
      const activeComp = companies.find((c) => c.lines.some((l) => l.odds_id === activeOid)) || companies[0] || null;
      const ticks = state.xinqiuDetailCache[`${cKey}_${activeOid}`] || (activeOid === payload?.default_odds_id ? payload?.default_ticks : []) || [];

      const chrono = ticks.map((r, i) => ({ ...r, prev: i > 0 ? ticks[i - 1] : null }));
      const descTicks = chrono.slice().reverse();

      const compButtonsHtml = companies.length
        ? companies
            .map((c) => {
              const isAct = activeComp && c.company_id === activeComp.company_id;
              return `
                <button type="button" class="xq-comp-btn ${c.is_hkjc ? "is-hkjc" : ""} ${isAct ? "is-active" : ""}" data-xq-oid="${esc(c.main_odds_id)}" title="${esc(c.name)}">
                  <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(shortCompanyName(c.name))}</span>
                  ${isAct ? `<span style="flex-shrink:0">▸</span>` : ""}
                </button>`;
            })
            .join("")
        : `<div style="padding:14px 8px;font-size:11px;color:var(--text-tertiary)">${state.xinqiuLoading ? "抓取中…" : "暫無開盤"}</div>`;

      const linePillsHtml =
        activeComp && activeComp.lines.length > 1
          ? `
            <div class="chip-scroll" style="padding:6px 8px;border-bottom:1px solid var(--divider)">
              ${activeComp.lines
                .map(
                  (ln, idx) => `
                  <button type="button" class="filter-chip tabular ${ln.odds_id === activeOid ? "is-active" : ""}" data-xq-oid="${esc(ln.odds_id)}" style="padding:3px 8px;font-size:11px">
                    ${idx === 0 ? "主盤" : `副盤${idx}`} (${ln.live_line ?? "—"})
                  </button>`
                )
                .join("")}
            </div>`
          : "";

      const detailRowsHtml = descTicks.length
        ? descTicks
            .map((r) => {
              const hCls = r.prev && r.home != null && r.prev.home != null
                ? (r.home < r.prev.home ? "delta-down" : (r.home > r.prev.home ? "delta-up" : ""))
                : "";
              const aCls = r.prev && r.away != null && r.prev.away != null
                ? (r.away < r.prev.away ? "delta-down" : (r.away > r.prev.away ? "delta-up" : ""))
                : "";
              const stCls = r.stage === "滾" ? "is-run" : (r.stage === "早" ? "is-early" : "");
              return `
                <div class="xq-tick-row tabular">
                  ${formatXqTimeHtml(r.time)}
                  <span class="xq-stage ${stCls}">${esc(r.stage)}</span>
                  <span class="${hCls}" style="font-weight:700;text-align:right">${fmtOdds(r.home)}</span>
                  <span style="text-align:center;font-weight:700">${esc(r.line != null ? r.line : "—")}</span>
                  <span class="${aCls}" style="font-weight:700;text-align:right">${fmtOdds(r.away)}</span>
                </div>`;
            })
            .join("")
        : `<div style="padding:26px 12px;text-align:center;font-size:12px;color:var(--text-tertiary)">${state.xinqiuLoading ? "正在從新球體育即時讀取詳細變化…" : "點擊左側莊家載入完整變水紀錄"}</div>`;

      return `
        <div class="surface-tile" style="display:flex;flex-direction:column;gap:10px">
          ${marketBarHtml}
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <span class="tile-kicker tabular" id="chart-hover-readout">${esc(series.title)}</span>
            <span class="hkjc-badge tabular">新球體育 · ${companies.length} 家莊家</span>
          </div>
          <div class="canvas-frame">
            <canvas id="odds-trend-canvas"></canvas>
          </div>
        </div>

        <div class="xq-split">
          <div class="xq-comp-list">
            <div class="xq-comp-hdr">
              <span>公司 (${companies.length})</span>
            </div>
            ${compButtonsHtml}
          </div>
          <div class="xq-detail-pane">
            <div class="xq-detail-hdr tabular">
              <span class="xq-detail-title">${activeComp ? esc(activeComp.name) : "詳細變化"} · 詳細變化</span>
              <span style="color:var(--accent-cyan);flex-shrink:0">共 ${descTicks.length} 次</span>
            </div>
            ${linePillsHtml}
            <div class="xq-tick-row" style="font-size:10px;color:var(--text-tertiary);background:hsla(0,0%,100%,0.02)">
              <span>時間</span>
              <span style="text-align:center">盤</span>
              <span style="text-align:right">${xqMeta.kind === 1 || xqMeta.kind === 3 ? "大水" : "主水"}</span>
              <span style="text-align:center">盤口</span>
              <span style="text-align:right">${xqMeta.kind === 1 || xqMeta.kind === 3 ? "細水" : "客水"}</span>
            </div>
            ${detailRowsHtml}
          </div>
        </div>`;
    }

    // --- MODE B: 1X2 (勝平負) ALL OUTER BOOKMAKERS + HKJC COMPLETE LOG ---
    const euBooks = det?.eu_detail?.bookmakers || [];
    const hists = det?.eu_detail?.histories || {};
    const booksWithHist = euBooks.filter((b) => (hists[b.key] || []).length > 0);
    const visibleChips = state.showAllBookmakers ? booksWithHist : booksWithHist.slice(0, 14);
    const visibleTableBooks = state.showAllBookmakers ? euBooks : euBooks.slice(0, 16);

    const chronoList =
      series.rawTicks && series.rawTicks.length
        ? series.rawTicks.map((r, i) => ({
            seq: r.seq || i + 1,
            time: r.time,
            stage: r.stage || (i === 0 ? "初盤" : "變水"),
            v1: r.home,
            vm: r.draw,
            v2: r.away,
          }))
        : series.points.map((r, i) => ({
            seq: i + 1,
            time: r.time,
            stage: r.stage || (i === 0 ? "初盤" : "即時"),
            v1: r.a,
            vm: r.mid,
            v2: r.b,
          }));
    const displayTicks = chronoList.map((row, idx) => ({ ...row, prev: idx > 0 ? chronoList[idx - 1] : null })).reverse();

    return `
      <div class="surface-tile" style="display:flex;flex-direction:column;gap:10px">
        ${marketBarHtml}
        <span class="tile-kicker tabular" id="chart-hover-readout">${esc(series.title)}</span>
        <div class="chip-scroll">
          ${visibleChips
            .map(
              (b) => `
              <button type="button" class="filter-chip ${b.key === "hkjc" ? "hkjc-chip" : ""} ${state.oddsBookmakerKey === b.key ? "is-active" : ""}" data-odds-bk="${esc(b.key)}">
                <span>${esc(b.name)}</span>
                <span class="tabular" style="opacity:.75">(${(hists[b.key] || []).length}次)</span>
              </button>`
            )
            .join("")}
          ${
            booksWithHist.length > 14
              ? `<button type="button" class="filter-chip" id="btn-toggle-all-books">${state.showAllBookmakers ? "收起莊家" : `展開全部 (${booksWithHist.length}家)`}</button>`
              : ""
          }
        </div>
        <div class="canvas-frame">
          <canvas id="odds-trend-canvas"></canvas>
        </div>
      </div>

      <div class="surface-tile">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px">
          <span class="tile-kicker">勝平負完整變水紀錄（每一次變化全部列出）</span>
          <span class="hkjc-badge tabular">共 ${displayTicks.length} 次</span>
        </div>
        <div class="ticks-scroll-wrap tabular">
          <table class="data-table">
            <thead>
              <tr><th>#</th><th>更新時間</th><th>階段</th><th>主勝</th><th>和局</th><th>客勝</th></tr>
            </thead>
            <tbody>
              ${displayTicks
                .map(
                  (r) => `
                <tr>
                  <td style="color:var(--text-tertiary)">#${r.seq}</td>
                  <td>${esc(r.time)}</td>
                  <td><span class="res-tag ${r.stage === "初盤" ? "res-draw" : "res-win"}">${esc(r.stage)}</span></td>
                  <td><strong>${fmtOdds(r.v1)}</strong>${r.prev ? stepDeltaHtml(r.prev.v1, r.v1) : ""}</td>
                  <td><strong>${fmtOdds(r.vm)}</strong>${r.prev ? stepDeltaHtml(r.prev.vm, r.vm) : ""}</td>
                  <td><strong>${fmtOdds(r.v2)}</strong>${r.prev ? stepDeltaHtml(r.prev.v2, r.v2) : ""}</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      ${
        euBooks.length
          ? `
        <div class="surface-tile">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;gap:8px">
            <span class="tile-kicker">香港馬會 & 全部外圍莊家 (${euBooks.length} 家)</span>
            ${euBooks.length > 16 ? `<button type="button" class="filter-chip" id="btn-toggle-all-books-tbl" style="padding:3px 10px;font-size:11px">${state.showAllBookmakers ? "只看主流" : `展開全部 ${euBooks.length} 家`}</button>` : ""}
          </div>
          <div class="ticks-scroll-wrap tabular">
            <table class="data-table">
              <thead>
                <tr><th>莊家 (點擊看變水)</th><th>初盤 (主/和/客)</th><th>即時 (主/和/客)</th><th>返還率</th></tr>
              </thead>
              <tbody>
                ${visibleTableBooks
                  .map(
                    (b) => `
                  <tr data-odds-bk="${esc(b.key)}" style="cursor:pointer;${b.key === "hkjc" ? "background:var(--accent-hkjc-soft)" : b.key === state.oddsBookmakerKey ? "background:var(--accent-cyan-soft)" : ""}">
                    <td><strong>${esc(b.name)}</strong> <span style="color:var(--text-tertiary);font-size:10.5px">(${(hists[b.key] || []).length}次)</span></td>
                    <td>${fmtOdds(b.open[0])} / ${fmtOdds(b.open[1])} / ${fmtOdds(b.open[2])}</td>
                    <td><strong>${fmtOdds(b.live[0])}</strong>${deltaArrowHtml(b.open[0], b.live[0])} / <strong>${fmtOdds(b.live[1])}</strong>${deltaArrowHtml(b.open[1], b.live[1])} / <strong>${fmtOdds(b.live[2])}</strong>${deltaArrowHtml(b.open[2], b.live[2])}</td>
                    <td>${b.return_rate ? `${b.return_rate}%` : "—"}</td>
                  </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>`
          : ""
      }`;
  }

  function wireOddsTabControls(m, det) {
    document.querySelectorAll("[data-chart-mkt]").forEach((btn) => {
      btn.onclick = () => {
        state.oddsChartMarket = btn.dataset.chartMkt;
        state.xinqiuSelectedOddsId = "";
        state.chartHoverIndex = -1;
        if (state.oddsChartMarket.startsWith("xq")) {
          const kind = Number(state.oddsChartMarket.slice(2));
          ensureXinqiuCompanies(m.id, kind, state.xinqiuIsHalf, false);
        } else {
          renderInspector();
        }
      };
    });
    document.querySelectorAll("[data-xq-half]").forEach((btn) => {
      btn.onclick = () => {
        state.xinqiuIsHalf = Number(btn.dataset.xqHalf);
        state.xinqiuSelectedOddsId = "";
        state.chartHoverIndex = -1;
        if (state.oddsChartMarket.startsWith("xq")) {
          const kind = Number(state.oddsChartMarket.slice(2));
          ensureXinqiuCompanies(m.id, kind, state.xinqiuIsHalf, false);
        }
      };
    });
    document.querySelectorAll("[data-xq-oid]").forEach((btn) => {
      btn.onclick = () => {
        const oid = btn.dataset.xqOid;
        const kind = state.oddsChartMarket.startsWith("xq") ? Number(state.oddsChartMarket.slice(2)) : 0;
        state.chartHoverIndex = -1;
        ensureXinqiuDetail(m.id, kind, state.xinqiuIsHalf, oid, false);
      };
    });
    document.querySelectorAll("[data-odds-bk]").forEach((el) => {
      el.onclick = () => {
        state.oddsBookmakerKey = el.dataset.oddsBk;
        state.oddsChartMarket = "eu";
        state.chartHoverIndex = -1;
        renderInspector();
      };
    });
    ["btn-toggle-all-books", "btn-toggle-all-books-tbl"].forEach((id) => {
      const btn = document.getElementById(id);
      if (btn) {
        btn.onclick = () => {
          state.showAllBookmakers = !state.showAllBookmakers;
          renderInspector();
        };
      }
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
      return `<div class="surface-tile" style="color:var(--text-tertiary)">此場賽事暫無公佈戰績與盤路資料（可點擊右上角「更新快照」重新同步）。</div>`;
    }
    const pl = det.panlu;
    const hs = pl.home_summary || {};
    const as = pl.away_summary || {};
    const dispHome = teamName(m, "home");
    const dispAway = teamName(m, "away");

    return `
      <div class="two-col-grid tabular">
        <div class="surface-tile">
          <div class="tile-kicker">${esc(dispHome)} · 近 ${hs.count || 0} 場盤路統計</div>
          <div class="tile-main" style="color:var(--accent-cyan)">勝率 ${hs.win_rate ?? 0}% · 贏盤率 ${hs.cover_rate ?? 0}%</div>
          <div class="tile-sub">${hs.wins || 0}勝 ${hs.draws || 0}和 ${hs.losses || 0}負 · 大球率 ${hs.over_rate ?? 0}% · 場均 ${hs.avg_gf ?? 0}入 / ${hs.avg_ga ?? 0}失</div>
        </div>
        <div class="surface-tile">
          <div class="tile-kicker">${esc(dispAway)} · 近 ${as.count || 0} 場盤路統計</div>
          <div class="tile-main" style="color:var(--accent-hkjc)">勝率 ${as.win_rate ?? 0}% · 贏盤率 ${as.cover_rate ?? 0}%</div>
          <div class="tile-sub">${as.wins || 0}勝 ${as.draws || 0}和 ${as.losses || 0}負 · 大球率 ${as.over_rate ?? 0}% · 場均 ${as.avg_gf ?? 0}入 / ${as.avg_ga ?? 0}失</div>
        </div>
      </div>

      <div class="surface-tile">
        <div class="tile-kicker" style="margin-bottom:8px">雙方歷史對賽往績 (H2H)</div>
        ${renderPanluTable(pl.h2h)}
      </div>

      <div class="surface-tile">
        <div class="tile-kicker" style="margin-bottom:8px">${esc(dispHome)} — 近期戰績與亞盤贏輸盤路</div>
        ${renderPanluTable(pl.home_recent)}
      </div>

      <div class="surface-tile">
        <div class="tile-kicker" style="margin-bottom:8px">${esc(dispAway)} — 近期戰績與亞盤贏輸盤路</div>
        ${renderPanluTable(pl.away_recent)}
      </div>`;
  }

  // --- TAB 4: SCRAPED 2D TACTICAL PITCH LINEUP, MARKET VALUE & INJURIES ---
  function renderTabLineup(m, det) {
    if (!det || !det.lineup) {
      return `<div class="surface-tile" style="color:var(--text-tertiary)">此場賽事暫未公佈首發陣容與傷停名單（可點擊右上角「更新快照」重新同步）。</div>`;
    }
    const lu = det.lineup;
    const inj = det.injuries || { home: [], away: [] };
    const hasPitch = (lu.home_rows && lu.home_rows.length) || (lu.away_rows && lu.away_rows.length);
    const dispHome = teamName(m, "home");
    const dispAway = teamName(m, "away");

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
            <span>${esc(dispHome)} ${lu.home_formation ? `(${esc(lu.home_formation)})` : ""} ${lu.home_coach ? `· 主帥 ${esc(lu.home_coach)}` : ""}</span>
            <span>${esc(lu.title || "預計陣容")}（點擊球員睇身高/身價）</span>
          </div>
          <div class="pitch-half">
            ${renderPitchRows(lu.home_rows || [], "shirt-home", dispHome)}
          </div>
          <div class="pitch-midline"></div>
          <div class="pitch-half">
            ${renderPitchRows(lu.away_rows || [], "shirt-away", dispAway)}
          </div>
          <div style="display:flex;justify-content:space-between;font-size:11.5px;color:#e2e8f0;font-weight:700">
            <span>${esc(dispAway)} ${lu.away_formation ? `(${esc(lu.away_formation)})` : ""} ${lu.away_coach ? `· 主帥 ${esc(lu.away_coach)}` : ""}</span>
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
            <span style="color:var(--accent-cyan)">${esc(dispHome)} 首發身價 €${(lu.home_value_wan_eur / 100).toFixed(2)}M</span>
            <span style="color:var(--accent-hkjc)">${esc(dispAway)} 首發身價 €${(lu.away_value_wan_eur / 100).toFixed(2)}M</span>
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
          <div class="tile-kicker" style="margin-bottom:6px">${esc(dispHome)} · 傷停與禁賽 (${(inj.home || []).length})</div>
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
          <div class="tile-kicker" style="margin-bottom:6px">${esc(dispAway)} · 傷停與禁賽 (${(inj.away || []).length})</div>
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
            <div class="tile-kicker" style="margin-bottom:5px">${esc(dispHome)} 後備名單</div>
            <div style="font-size:12px;color:var(--text-secondary);line-height:1.6">
              ${(lu.home_subs || []).map((s) => `${s.number ? `#${esc(s.number)}` : ""}${esc(s.name)}`).join(" · ") || "—"}
            </div>
          </div>
          <div class="surface-tile">
            <div class="tile-kicker" style="margin-bottom:5px">${esc(dispAway)} 後備名單</div>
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
    const dispHome = teamName(m, "home");
    const dispAway = teamName(m, "away");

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
          <span class="tile-kicker">球探技統攻防數據對比（${esc(dispHome)} vs ${esc(dispAway)}）</span>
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

    // Subfilter delegation (including Searchable League Picker trigger & 1-tap clear)
    const subWrap = document.getElementById("subfilter-chips");
    if (subWrap) {
      subWrap.addEventListener("click", (ev) => {
        if (ev.target.closest("[data-clear-league]")) {
          ev.stopPropagation();
          state.outerLeague = "all";
          renderSubfilters();
          renderMatchStream();
          return;
        }
        const chip = ev.target.closest("button");
        if (!chip) return;
        if (chip.dataset.openLeaguePicker) {
          openLeaguePicker();
          return;
        }
        if (chip.dataset.hkjcSub) state.hkjcSub = chip.dataset.hkjcSub;
        if (chip.dataset.eliteSub) state.eliteSub = chip.dataset.eliteSub;
        if (chip.dataset.outerStatus) state.outerStatus = chip.dataset.outerStatus;
        if (chip.dataset.outerLeague) state.outerLeague = chip.dataset.outerLeague;
        renderSubfilters();
        renderMatchStream();
      });
    }

    // Searchable League Picker Modal events
    const lgBackdrop = document.getElementById("league-picker-backdrop");
    const lgClose = document.getElementById("btn-close-league-sheet");
    const lgSearch = document.getElementById("league-search-input");
    const lgHkBtn = document.getElementById("btn-league-hkjc-only");
    const lgGrid = document.getElementById("league-picker-grid");

    if (lgClose && lgBackdrop) {
      lgClose.addEventListener("click", () => { lgBackdrop.hidden = true; });
    }
    if (lgBackdrop) {
      lgBackdrop.addEventListener("click", (ev) => {
        if (ev.target === lgBackdrop) lgBackdrop.hidden = true;
      });
    }
    if (lgSearch) {
      lgSearch.addEventListener("input", () => {
        state.leagueSearchQuery = lgSearch.value || "";
        renderLeaguePickerGrid();
      });
    }
    if (lgHkBtn) {
      lgHkBtn.addEventListener("click", () => {
        state.leagueHkjcOnly = !state.leagueHkjcOnly;
        renderLeaguePickerGrid();
      });
    }
    if (lgGrid && lgBackdrop) {
      lgGrid.addEventListener("click", (ev) => {
        const btn = ev.target.closest("[data-pick-league]");
        if (!btn) return;
        state.outerLeague = btn.dataset.pickLeague;
        lgBackdrop.hidden = true;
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
        state.xinqiuSelectedOddsId = "";
        state.chartHoverIndex = -1;
        document.body.classList.add("mobile-detail-open");
        renderMatchStream();
        ensureMatchDetail(mid, false);
        const kind = state.oddsChartMarket.startsWith("xq") ? Number(state.oddsChartMarket.slice(2)) : 0;
        ensureXinqiuCompanies(mid, kind, state.xinqiuIsHalf, false);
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
        state.xinqiuSelectedOddsId = "";
        document.body.classList.add("mobile-detail-open");
        renderMatchStream();
        ensureMatchDetail(mid, false);
        const kind = state.oddsChartMarket.startsWith("xq") ? Number(state.oddsChartMarket.slice(2)) : 0;
        ensureXinqiuCompanies(mid, kind, state.xinqiuIsHalf, false);
      });
    }

    // Inspector tabs
    document.querySelectorAll(".insp-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.inspectorTab = btn.dataset.tab;
        if (state.inspectorTab === "odds" && state.selectedMatchId && state.oddsChartMarket.startsWith("xq")) {
          const kind = Number(state.oddsChartMarket.slice(2));
          ensureXinqiuCompanies(state.selectedMatchId, kind, state.xinqiuIsHalf, false);
        } else {
          renderInspector();
        }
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

    initSwipeBackGesture();

    window.addEventListener("resize", () => {
      if (state.inspectorTab === "odds") {
        const m = getSelectedMatch();
        if (m) drawOddsCanvas(m, state.detailsCache[m.id]);
      }
    });
  }

  // Native iOS 2026 Interactive Right-Swipe Back Gesture
  function initSwipeBackGesture() {
    const panel = document.getElementById("match-inspector-panel");
    const backdrop = document.getElementById("player-popover-backdrop");
    if (!panel) return;

    let indicator = document.getElementById("ios-swipe-back-pill");
    if (!indicator) {
      indicator = document.createElement("div");
      indicator.id = "ios-swipe-back-pill";
      indicator.className = "swipe-back-pill";
      indicator.setAttribute("aria-hidden", "true");
      indicator.textContent = "‹";
      document.body.appendChild(indicator);
    }

    let startX = 0;
    let startY = 0;
    let startTime = 0;
    let tracking = false;
    let lockedHorizontal = false;
    let isEdgeStart = false;
    let lastDx = 0;

    function resetIndicator() {
      indicator.classList.remove("is-visible", "is-ready");
      indicator.style.transform = "translate(-120%, -50%)";
    }

    function canSwipeTarget(target, edgeStart) {
      if (edgeStart) return true;
      const scroller = target.closest(".chip-scroll, .data-table-wrap, .inspector-tabs");
      if (scroller && scroller.scrollLeft > 2) return false;
      return true;
    }

    panel.addEventListener(
      "touchstart",
      (ev) => {
        if (!document.body.classList.contains("mobile-detail-open")) return;
        if (ev.touches.length !== 1) return;
        const t = ev.touches[0];
        isEdgeStart = t.clientX <= 56;
        if (!canSwipeTarget(ev.target, isEdgeStart)) return;

        startX = t.clientX;
        startY = t.clientY;
        startTime = performance.now();
        tracking = true;
        lockedHorizontal = false;
        lastDx = 0;
      },
      { passive: true }
    );

    panel.addEventListener(
      "touchmove",
      (ev) => {
        if (!tracking || ev.touches.length !== 1) return;
        const t = ev.touches[0];
        const dx = t.clientX - startX;
        const dy = t.clientY - startY;

        if (!lockedHorizontal) {
          if (Math.abs(dy) > 14 && Math.abs(dy) > Math.abs(dx)) {
            tracking = false;
            return;
          }
          if (dx > 12 && dx > Math.abs(dy) * 1.3) {
            lockedHorizontal = true;
            panel.classList.remove("is-settling");
            panel.classList.add("is-swiping");
          } else {
            return;
          }
        }

        if (ev.cancelable) ev.preventDefault();
        lastDx = Math.max(0, dx);
        const w = window.innerWidth || 390;
        const threshold = Math.min(110, w * 0.28);

        panel.style.transform = `translateX(${lastDx}px)`;
        const progress = Math.min(1, lastDx / threshold);
        indicator.classList.add("is-visible");
        indicator.classList.toggle("is-ready", progress >= 1);
        indicator.style.transform = `translate(${Math.round(-120 + progress * 126)}%, -50%) scale(${(0.86 + progress * 0.18).toFixed(2)})`;
      },
      { passive: false }
    );

    function finishSwipe() {
      if (!tracking) return;
      tracking = false;
      if (!lockedHorizontal) return;
      lockedHorizontal = false;

      const elapsed = Math.max(1, performance.now() - startTime);
      const velocity = lastDx / elapsed; // px/ms
      const w = window.innerWidth || 390;
      const threshold = Math.min(110, w * 0.28);
      const shouldDismiss = lastDx >= threshold || (lastDx >= 42 && velocity >= 0.42);

      panel.classList.remove("is-swiping");
      panel.classList.add("is-settling");
      resetIndicator();

      if (shouldDismiss) {
        panel.style.transform = `translateX(${w}px)`;
        panel.style.opacity = "0.65";
        setTimeout(() => {
          document.body.classList.remove("mobile-detail-open");
          panel.classList.remove("is-settling");
          panel.style.transform = "";
          panel.style.opacity = "";
        }, 235);
      } else {
        panel.style.transform = "translateX(0)";
        setTimeout(() => {
          panel.classList.remove("is-settling");
          panel.style.transform = "";
        }, 240);
      }
    }

    panel.addEventListener("touchend", finishSwipe, { passive: true });
    panel.addEventListener("touchcancel", finishSwipe, { passive: true });

    // Also allow right-swipe on player bio popover sheet to dismiss it
    if (backdrop) {
      let pStartX = 0;
      backdrop.addEventListener(
        "touchstart",
        (ev) => {
          if (ev.touches.length === 1) pStartX = ev.touches[0].clientX;
        },
        { passive: true }
      );
      backdrop.addEventListener(
        "touchend",
        (ev) => {
          if (ev.changedTouches.length === 1 && ev.changedTouches[0].clientX - pStartX > 65) {
            backdrop.hidden = true;
          }
        },
        { passive: true }
      );
    }
  }

  // -------------------------------------------------------------------------
  // VERSION NUMBER & AUTOMATIC VERSION UPDATE SYSTEM
  // -------------------------------------------------------------------------
  function initVersionAutoUpdater() {
    const verPill = document.getElementById("btn-version-pill");
    const banner = document.getElementById("update-banner");
    const bannerMsg = document.getElementById("update-banner-msg");
    const btnApplyNow = document.getElementById("btn-apply-update-now");
    const btnDismiss = document.getElementById("btn-dismiss-update");
    const modalBackdrop = document.getElementById("version-modal-backdrop");
    const btnCloseModal = document.getElementById("btn-close-version-sheet");
    const modalSub = document.getElementById("version-modal-sub");
    const curLbl = document.getElementById("ver-current-label");
    const remoteStatus = document.getElementById("ver-remote-status");
    const notesList = document.getElementById("ver-notes-list");
    const chkAuto = document.getElementById("chk-auto-update");
    const btnCheckNow = document.getElementById("btn-check-update-now");
    const btnForceReload = document.getElementById("btn-force-reload-now");
    const apiInput = document.getElementById("api-base-input");
    const btnSaveApi = document.getElementById("btn-save-api-base");

    let pendingRemote = null;
    let countdownTimer = null;
    let latestInfo = {
      version: APP_VERSION,
      build: APP_BUILD,
      notes: [
        "修復手機版新球體育「公司 | 詳細變化」雙欄重疊與截斷問題",
        "修復手機版上方模式膠囊、淺色按鈕換行及賽事卡水位截斷",
        "新增版本號顯示與自動檢測新版本並自動無快取更新",
      ],
    };

    if (verPill) verPill.textContent = `v${APP_VERSION}`;
    if (curLbl) curLbl.textContent = `v${APP_VERSION} (${APP_BUILD})`;
    if (modalSub) modalSub.textContent = `當前版本 v${APP_VERSION} · Build ${APP_BUILD}`;

    function isAutoUpdateEnabled() {
      try {
        return localStorage.getItem("yuce_auto_update") !== "0";
      } catch (_e) {
        return true;
      }
    }

    if (chkAuto) {
      chkAuto.checked = isAutoUpdateEnabled();
      chkAuto.addEventListener("change", () => {
        try {
          localStorage.setItem("yuce_auto_update", chkAuto.checked ? "1" : "0");
        } catch (_e) {}
      });
    }

    if (apiInput) {
      apiInput.value = getApiBase();
    }
    if (btnSaveApi && apiInput) {
      btnSaveApi.addEventListener("click", () => {
        const val = apiInput.value.trim().replace(/\/+$/, "");
        try {
          if (val) localStorage.setItem("yuce_api_base", val);
          else localStorage.removeItem("yuce_api_base");
        } catch (_e) {}
        applyHardReload(APP_VERSION, String(Date.now()));
      });
    }

    function renderNotes(notes) {
      if (!notesList) return;
      const arr = Array.isArray(notes) && notes.length ? notes : latestInfo.notes;
      notesList.innerHTML = arr
        .map((n) => `<li class="signal-item"><span class="signal-bullet"></span><span>${esc(n)}</span></li>`)
        .join("");
    }
    renderNotes(latestInfo.notes);

    async function applyHardReload(targetVer, targetBuild) {
      if (countdownTimer) {
        clearInterval(countdownTimer);
        countdownTimer = null;
      }
      try {
        if ("caches" in window) {
          const keys = await caches.keys();
          await Promise.all(keys.map((k) => caches.delete(k)));
        }
      } catch (_e) {}
      const url = new URL(window.location.href);
      url.searchParams.set("v", targetVer || APP_VERSION);
      url.searchParams.set("b", targetBuild || String(Date.now()));
      window.location.replace(url.toString());
    }

    function showUpdateAvailable(remote) {
      pendingRemote = remote;
      if (verPill) {
        verPill.classList.add("has-update");
        verPill.textContent = `v${APP_VERSION} → v${remote.version}`;
      }
      if (remoteStatus) {
        remoteStatus.style.color = "var(--water-drop)";
        remoteStatus.textContent = `發現新版本 v${remote.version} (${remote.build || ""})`;
      }
      renderNotes(remote.notes);

      if (banner && bannerMsg) {
        banner.hidden = false;
        if (isAutoUpdateEnabled()) {
          let sec = 3;
          bannerMsg.textContent = `發現新版本 v${remote.version} · ${sec} 秒後自動更新…`;
          if (countdownTimer) clearInterval(countdownTimer);
          countdownTimer = setInterval(() => {
            sec -= 1;
            if (sec <= 0) {
              clearInterval(countdownTimer);
              countdownTimer = null;
              applyHardReload(remote.version, remote.build);
            } else {
              bannerMsg.textContent = `發現新版本 v${remote.version} · ${sec} 秒後自動更新…`;
            }
          }, 1000);
        } else {
          bannerMsg.textContent = `發現新版本 v${remote.version}，點擊立即套用`;
        }
      }
    }

    async function checkForUpdate(manual = false) {
      if (remoteStatus && manual) {
        remoteStatus.style.color = "var(--accent-cyan)";
        remoteStatus.textContent = "正在檢查最新版本…";
      }
      const candidates = [];
      if (state.liveApiAvailable) candidates.push(apiUrl(`/api/version?t=${Date.now()}`));
      candidates.push(`./version.json?t=${Date.now()}`);

      let remote = null;
      for (const u of candidates) {
        try {
          const res = await fetch(u, { cache: "no-store" });
          if (res.ok) {
            const json = await res.json();
            if (json && json.version) {
              remote = json;
              break;
            }
          }
        } catch (_e) {}
      }

      if (!remote) {
        if (remoteStatus) {
          remoteStatus.style.color = "var(--text-tertiary)";
          remoteStatus.textContent = `v${APP_VERSION}（離線/快照模式）`;
        }
        return;
      }

      latestInfo = remote;
      renderNotes(remote.notes);
      const isNewer =
        String(remote.version) !== String(APP_VERSION) ||
        (remote.build && String(remote.build) !== String(APP_BUILD));

      if (isNewer) {
        showUpdateAvailable(remote);
      } else {
        if (remoteStatus) {
          remoteStatus.style.color = "var(--accent-hkjc)";
          remoteStatus.textContent = `已是最新版本 v${remote.version}`;
        }
      }
    }

    if (verPill && modalBackdrop) {
      verPill.addEventListener("click", () => {
        modalBackdrop.hidden = false;
        checkForUpdate(true);
      });
    }
    if (btnCloseModal && modalBackdrop) {
      btnCloseModal.addEventListener("click", () => {
        modalBackdrop.hidden = true;
      });
    }
    if (modalBackdrop) {
      modalBackdrop.addEventListener("click", (ev) => {
        if (ev.target === modalBackdrop) modalBackdrop.hidden = true;
      });
    }
    if (btnCheckNow) {
      btnCheckNow.addEventListener("click", () => checkForUpdate(true));
    }
    if (btnForceReload) {
      btnForceReload.addEventListener("click", () =>
        applyHardReload(pendingRemote?.version || APP_VERSION, String(Date.now()))
      );
    }
    if (btnApplyNow) {
      btnApplyNow.addEventListener("click", () =>
        applyHardReload(pendingRemote?.version || APP_VERSION, pendingRemote?.build || String(Date.now()))
      );
    }
    if (btnDismiss && banner) {
      btnDismiss.addEventListener("click", () => {
        if (countdownTimer) {
          clearInterval(countdownTimer);
          countdownTimer = null;
        }
        banner.hidden = true;
      });
    }

    // Check shortly after boot, every 60s, and whenever user returns to tab
    setTimeout(() => checkForUpdate(false), 1800);
    setInterval(() => checkForUpdate(false), 60000);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") checkForUpdate(false);
    });
  }

  const topSnapBtn = document.getElementById("btn-update-snapshot");
  if (topSnapBtn) {
    topSnapBtn.addEventListener("click", () => refreshLiveSnapshot(true));
  }
  const mobSnapBtn = document.getElementById("btn-mobile-update-snapshot");
  if (mobSnapBtn) {
    mobSnapBtn.addEventListener("click", () => refreshLiveSnapshot(true));
  }

  bindGlobalEvents();
  initVersionAutoUpdater();
  loadInitialSnapshot();
})();
