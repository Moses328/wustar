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


def export_static_snapshot(max_details: int = 14) -> str:
    """Export real scraped overview + top match deep details into live_snapshot.js."""
    if not engine.matches:
        engine.sync_all_matches()

    overview = engine.get_overview_payload()
    matches = overview.get("matches", [])

    # Pick top HKJC upcoming/live matches + top outer matches to pre-bundle full deep details
    hkjc_candidates = [
        m["id"]
        for m in matches
        if m.get("is_hkjc") and m["status"]["group"] in ("live", "upcoming")
    ]
    other_candidates = [
        m["id"]
        for m in matches
        if not m.get("is_hkjc") and m["status"]["group"] in ("live", "upcoming")
    ]
    target_ids = (hkjc_candidates[:10] + other_candidates[:4])[:max_details]
    if "3008439" in engine.matches and "3008439" not in target_ids:
        target_ids.insert(0, "3008439")

    details_map = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(engine.get_match_detail, mid): mid for mid in target_ids}
        for fut, mid in futs.items():
            try:
                det = fut.result()
                if det:
                    details_map[mid] = det
            except Exception:
                pass

    # Refresh overview so enriched predictions are reflected
    overview = engine.get_overview_payload()
    snap = {"overview": overview, "details": details_map}
    out_path = os.path.join(ROOT_DIR, "live_snapshot.js")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("window.__YUCE_SNAPSHOT__ = ")
        json.dump(snap, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")
    return out_path


def background_poller(interval_sec: int = 15) -> None:
    tick = 0
    while True:
        time.sleep(interval_sec)
        tick += 1
        try:
            # Refresh HKJC 1x2 headers every 3rd cycle (~45s), bulk Asian/O-U/Live scores every 15s
            engine.sync_all_matches(force_hkjc_refresh=(tick % 3 == 0))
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
        if parsed.path == "/api/refresh":
            payload = engine.sync_all_matches(force_hkjc_refresh=True)
            self._send_json(payload)
            return
        self._send_json({"error": "Not found"}, status=404)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/matches":
            if not engine.matches:
                engine.sync_all_matches()
            self._send_json(engine.get_overview_payload())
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

            q: "queue.Queue[dict]" = queue.Queue(maxsize=32)
            engine.subscribe_sse(q)
            try:
                hello = json.dumps({"type": "connected", "updated_at": engine.last_sync_iso}, ensure_ascii=False)
                self.wfile.write(f"data: {hello}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=18)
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
    parser = argparse.ArgumentParser(description="Titan007 + HKJC Live Prediction Server")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "18780")))
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--export-snapshot", action="store_true")
    args = parser.parse_args()

    print("[yuce] Initial live sync from Titan007 (球探體育) & HKJC (香港馬會)...", flush=True)
    t0 = time.time()
    ov = engine.sync_all_matches()
    print(
        f"[yuce] Synced {ov['counts']['total_outer']} outer matches "
        f"({ov['counts']['hkjc_total']} HKJC matches) in {time.time() - t0:.2f}s.",
        flush=True,
    )

    if args.export_snapshot:
        out_file = export_static_snapshot()
        print(f"[yuce] Snapshot exported to {out_file}", flush=True)
        return

    poller = threading.Thread(target=background_poller, args=(8,), daemon=True)
    poller.start()

    httpd = ThreadingHTTPServer((args.host, args.port), YuceRequestHandler)
    print(f"[yuce] Live server listening on http://{args.host}:{args.port}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
