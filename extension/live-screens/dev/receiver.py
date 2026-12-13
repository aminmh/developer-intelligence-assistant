"""Stand-in for the desktop helper's /live-views endpoint, for trying the extension before the helper has one.

    python3 dev/receiver.py [--port 47899] [--routes routes.json]

--routes is a JSON list of route templates (the UI map's routes[].path); each view's path is printed with the template
it resolves to, using the same rules as app/projects/frontend/route_match.py. Chrome's extension setting `helper`
must point at this port: in the service worker console, chrome.storage.local.set({helper: 'http://127.0.0.1:47899'}).
"""
import argparse
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, __file__.rsplit("/extension/", 1)[0] + "/api/Python-Service/app")
try:
    from projects.frontend.route_match import RouteMatcher
except Exception:  # run outside the repo: print paths only
    RouteMatcher = None

MATCHER = None


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._reply(200, b'{"ok": true, "api_version": 0}') if self.path == "/health" else self._reply(404)

    def do_OPTIONS(self):
        self._reply(204)

    def do_POST(self):
        if self.path != "/live-views":
            return self._reply(404)
        body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 65536)) or b"{}")
        for span in body.get("spans", []):
            name = span.get("route") or (MATCHER.match(span["path"]) if MATCHER and span.get("path") else span.get("path"))
            vitals = {k: span[k] for k in ("ttfb_ms", "fcp_ms", "lcp_ms", "cls") if k in span}
            print(f"{body.get('origin')}  {span.get('path') or span.get('route')}  ->  {name}  {span.get('duration_ms')}ms  {vitals}", flush=True)
        self._reply(204)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=47899)
    parser.add_argument("--routes")
    args = parser.parse_args()
    if args.routes and RouteMatcher:
        MATCHER = RouteMatcher(json.load(open(args.routes)))
    print(f"listening on 127.0.0.1:{args.port}", flush=True)
    HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
