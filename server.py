#!/usr/bin/env python3
"""
Live Titan007 + HKJC Football Prediction Server (server.py)
- Continuous 15-second background polling of Titan007 outer-market & HKJC water levels
- REST endpoints: /api/matches, /api/match/<id>, /api/refresh
- Real-time Server-Sent Events stream: /api/stream
- Snapshot generator (--export-snapshot) for static GitHub Pages / standalone preview fallback
"""

import argparse
import concurrent.futures
import json
import mimetypes
import os
import queue
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scraper import Titan007Engine

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
engine = Titan007Engine()


TOP_EU_KEYS = {
    "hkjc", "crown", "macauslot", "bet365", "pinnacle", "sbobet",
    "easybets", "vcbet", "m88", "12bet", "williamhill", "ladbrokes",
    "interwetten", "bwin", "18bet", "1xbet", "betfair", "unibet",
}


def _compact_detail_for_snapshot(det: dict) -> dict:
    """Keep full panlu/lineup/injuries/tech_stats while trimming 200+ obscure EU bookmakers."""
    out = {k: v for k, v in det.items() if k != "match"}
    eu = out.get("eu_detail")
    if isinstance(eu, dict):
        books = eu.get("bookmakers") or []
        kept_books = [b for b in books if b.get("key") in TOP_EU_KEYS]
        if len(kept_books) < 12:
            seen = {b.get("key") for b in kept_books}
            for b in books:
                if b.get("key") not in seen:
                    kept_books.append(b)
                    seen.add(b.get("key"))
                if len(kept_books) >= 14:
                    break
        kept_keys = {b.get("key") for b in kept_books}
        hists = eu.get("histories") or {}
        kept_hists = {}
        for k, arr in hists.items():
            if k in kept_keys and isinstance(arr, list):
                kept_hists[k] = arr[-40:] if len(arr) > 40 else arr
        out["eu_detail"] = {"bookmakers": kept_books, "histories": kept_hists}
    return out


def export_static_snapshot(max_details: int = 80, max_xinqiu: int = 10, provider: str = "auto") -> str:
    """Export real scraped overview + compact deep details into live_snapshot.js.
    Automatically uses official API-Football v3 when API_FOOTBALL_KEY is configured.
    """
    af_key = os.environ.get("API_FOOTBALL_KEY", "").strip()
    if provider == "api_football" or (provider == "auto" and af_key):
        if not af_key:
            raise RuntimeError("API_FOOTBALL_KEY environment variable is required for api_football provider.")
        from api_football import ApiFootballProvider

        af_host = os.environ.get("API_FOOTBALL_HOST", "v3.football.api-sports.io").strip()
        max_pages = int(os.environ.get("API_FOOTBALL_MAX_ODDS_PAGES", "6"))
        max_det = int(os.environ.get("API_FOOTBALL_MAX_DETAIL_MATCHES", "12"))
        prov = ApiFootballProvider(api_key=af_key, host=af_host)
        out_path, ov = prov.export_snapshot(
            out_path=os.path.join(ROOT_DIR, "live_snapshot.js"),
            max_odds_pages=max_pages,
            max_detail_matches=max_det,
        )
        print(
            f"[yuce][api-football] Exported {ov['counts']['total_outer']} matches "
            f"(focus/HKJC {ov['counts']['hkjc_total']}, API requests used: {ov['requests_used']}).",
            flush=True,
        )
        return out_path

    if not engine.matches:
        engine.sync_all_matches()

    overview = engine.get_overview_payload()
    matches = overview.get("matches", [])

    # Order priority: live -> upcoming (HKJC + earliest kickoff first) -> finished
    def _prio(m: dict) -> tuple:
        st = m.get("status") or {}
        grp = st.get("group", "upcoming")
        grp_rank = 0 if grp == "live" else (1 if grp == "upcoming" else 2)
        return (grp_rank, 0 if m.get("is_hkjc") else 1, st.get("kickoff_epoch") or 9999999999)

    ordered = sorted(matches, key=_prio)
    valid_ids = {m["id"] for m in matches}
    target_ids = [m["id"] for m in ordered][:max_details]

    prev_details = {}
    out_path = os.path.join(ROOT_DIR, "live_snapshot.js")
    if os.path.isfile(out_path):
        try:
            raw_prev = open(out_path, encoding="utf-8").read()
            prev_snap = json.loads(raw_prev.split("=", 1)[1].strip().rstrip(";"))
            prev_details = {k: v for k, v in (prev_snap.get("details") or {}).items() if k in valid_ids}
        except Exception:
            pass

    details_map = dict(prev_details)
    xinqiu_map = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futs = {pool.submit(engine.get_match_detail, mid): mid for mid in target_ids}
        for fut, mid in futs.items():
            try:
                det = fut.result()
                if det:
                    comp = _compact_detail_for_snapshot(det)
                    old_d = prev_details.get(mid) or {}
                    if not (comp.get("panlu") or {}).get("home_recent") and (old_d.get("panlu") or {}).get("home_recent"):
                        comp["panlu"] = old_d["panlu"]
                    if not (comp.get("lineup") or {}).get("home_rows") and (old_d.get("lineup") or {}).get("home_rows"):
                        comp["lineup"] = old_d["lineup"]
                    details_map[mid] = comp
            except Exception:
                if mid in prev_details:
                    details_map[mid] = prev_details[mid]

    # Pre-bundle Xinqiu Sports (新球體育) full companies + 詳細變化 for top live/upcoming/HKJC matches
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        xq_futs = {}
        for mid in target_ids[:max_xinqiu]:
            xq_futs[pool.submit(engine.fetch_xinqiu_companies, mid, 0, 0)] = (mid, "0_0")
            xq_futs[pool.submit(engine.fetch_xinqiu_companies, mid, 1, 0)] = (mid, "1_0")
        for fut, (mid, key) in xq_futs.items():
            try:
                res = fut.result()
                if res and res.get("companies"):
                    xinqiu_map.setdefault(mid, {})[key] = res
            except Exception:
                pass

    # Refresh overview so enriched predictions are reflected
    overview = engine.get_overview_payload()
    snap = {"overview": overview, "details": details_map, "xinqiu": xinqiu_map}
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("window.__YUCE_SNAPSHOT__ = ")
        json.dump(snap, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")
    return out_path


def fast_1s_delta_poller() -> None:
    """Zero-latency 1-second incremental poller pushing score & water deltas over SSE."""
    while True:
        t0 = time.monotonic()
        try:
            engine.poll_fast_1s_deltas()
        except Exception as exc:
            sys.stderr.write(f"[1s-delta] warning: {exc}\n")
        elapsed = time.monotonic() - t0
        time.sleep(max(0.25, 1.0 - elapsed))


def background_poller(interval_sec: int = 30) -> None:
    """Full schedule & multi-bookmaker sync every 30s (1s live deltas handled by fast_1s_delta_poller)."""
    tick = 0
    while True:
        time.sleep(interval_sec)
        tick += 1
        try:
            engine.sync_all_matches(force_hkjc_refresh=(tick % 2 == 0))
        except Exception as exc:
            sys.stderr.write(f"[poller] sync warning: {exc}\n")


class YuceRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send_json(self, data: object, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/api/refresh", "/api/snapshot-refresh"):
            try:
                engine.sync_all_matches(force_hkjc_refresh=True)
                out_file = export_static_snapshot()
                with open(out_file, "r", encoding="utf-8") as f:
                    raw = f.read()
                json_txt = raw.split("=", 1)[1].strip().rstrip(";")
                snap = json.loads(json_txt)
                self._send_json(snap)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)
            return
        self._send_json({"error": "Not found"}, status=404)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/version":
            vpath = os.path.join(ROOT_DIR, "version.json")
            if os.path.isfile(vpath):
                with open(vpath, "r", encoding="utf-8") as vf:
                    self._send_json(json.load(vf))
            else:
                self._send_json({"version": "2.1.0", "build": "20261229.2", "notes": []})
            return

        if path == "/api/matches":
            if not engine.matches:
                engine.sync_all_matches()
            self._send_json(engine.get_overview_payload())
            return

        if path == "/api/db-stats":
            self._send_json(
                {
                    "db_path": engine.db_path,
                    "summary": engine.storage.get_db_summary(),
                    "last_sync_write": engine.last_db_write_summary,
                }
            )
            return

        if path.startswith("/api/snapshots/"):
            mid = path.split("/api/snapshots/", 1)[1].strip("/")
            limit = int(qs.get("limit", ["120"])[0])
            snaps = engine.storage.get_match_snapshots(mid, limit=max(1, min(500, limit)))
            self._send_json({"match_id": mid, "count": len(snaps), "snapshots": snaps})
            return

        if path.startswith("/api/xinqiu-detail/"):
            mid = path.split("/api/xinqiu-detail/", 1)[1].strip("/")
            oddskind = int(qs.get("oddskind", ["0"])[0])
            oddsid = qs.get("oddsid", [""])[0]
            is_half = int(qs.get("isHalf", ["0"])[0])
            ticks = engine.fetch_xinqiu_detail(mid, oddskind, oddsid, is_half)
            self._send_json({"match_id": mid, "oddskind": oddskind, "odds_id": oddsid, "is_half": is_half, "ticks": ticks})
            return

        if path.startswith("/api/xinqiu/"):
            mid = path.split("/api/xinqiu/", 1)[1].strip("/")
            oddskind = int(qs.get("oddskind", ["0"])[0])
            is_half = int(qs.get("isHalf", ["0"])[0])
            res = engine.fetch_xinqiu_companies(mid, oddskind, is_half)
            self._send_json(res)
            return

        if path.startswith("/api/match/"):
            mid = path.split("/api/match/", 1)[1].strip("/")
            force = qs.get("refresh", ["0"])[0] == "1"
            if not engine.matches:
                engine.sync_all_matches()
            det = engine.get_match_detail(mid, force_refresh=force)
            if not det:
                self._send_json({"error": "Match not found"}, status=404)
            else:
                self._send_json(det)
            return

        if path == "/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            q: "queue.Queue[dict]" = queue.Queue(maxsize=64)
            engine.subscribe_sse(q)
            try:
                hello = json.dumps({"type": "connected", "updated_at": engine.last_sync_iso}, ensure_ascii=False)
                self.wfile.write(f"data: {hello}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=12)
                        payload = json.dumps(msg, ensure_ascii=False)
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                engine.unsubscribe_sse(q)
            return

        # Static file serving from ROOT_DIR
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        safe_path = os.path.normpath(os.path.join(ROOT_DIR, rel))
        if not safe_path.startswith(ROOT_DIR) or not os.path.isfile(safe_path):
            self._send_json({"error": "File not found"}, status=404)
            return

        ctype, _ = mimetypes.guess_type(safe_path)
        if safe_path.endswith(".js"):
            ctype = "application/javascript; charset=utf-8"
        elif safe_path.endswith(".css"):
            ctype = "text/css; charset=utf-8"
        elif safe_path.endswith(".html"):
            ctype = "text/html; charset=utf-8"

        with open(safe_path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    parser = argparse.ArgumentParser(description="Yuce Live Snapshot Server (API-Football v3 / Titan007)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "18780")))
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--export-snapshot", action="store_true")
    parser.add_argument("--provider", type=str, default="auto", choices=["auto", "api_football", "titan"])
    args = parser.parse_args()

    if args.export_snapshot:
        print(f"[yuce] Exporting on-demand live snapshot (provider={args.provider})...", flush=True)
        t0 = time.time()
        out_file = export_static_snapshot(provider=args.provider)
        print(f"[yuce] Snapshot exported to {out_file} in {time.time() - t0:.2f}s.", flush=True)
        return

    httpd = ThreadingHTTPServer((args.host, args.port), YuceRequestHandler)
    print(f"[yuce] Live Snapshot Server listening on http://{args.host}:{args.port} (no background crawler)", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
