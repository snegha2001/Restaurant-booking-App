"""Simple web UI for the three restaurant APIs (standard library only, no installs).

    /a  /b  /c            the same page, wired to restaurant A, B or C
    /api/<a|b|c>/...      proxy to that restaurant's API, adding its auth header (so the browser needs no CORS)

Run the restaurant APIs first (see ../README.md), then:  python3 server.py  and open http://127.0.0.1:8100/a"""
import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
PORT = int(os.getenv("UI_PORT", "8100"))
RESTAURANTS = {
    "a": {"base": os.getenv("A_URL", "http://127.0.0.1:8001"),
          "headers": {"X-API-Key": os.getenv("A_API_KEY", "restaurant-a-secret")}},
    "b": {"base": os.getenv("B_URL", "http://127.0.0.1:8002"),
          "headers": {"Authorization": "Bearer " + os.getenv("B_BEARER_TOKEN", "restaurant-b-secret")}},
    "c": {"base": os.getenv("C_URL", "http://127.0.0.1:8003"), "headers": {}},
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.route()

    def do_POST(self):
        self.route()

    def route(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if path in ("/a", "/b", "/c"):
            return self.send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path.startswith("/api/") and path[5:6] in RESTAURANTS and path[6:7] == "/":
            return self.proxy(path[5:6], path[7:])
        self.send(404, b"Not found", "text/plain")

    def proxy(self, key, rest):
        cfg = RESTAURANTS[key]
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        query = self.path.split("?", 1)[1] if "?" in self.path else ""
        url = f"{cfg['base']}/{rest}" + (f"?{query}" if query else "")
        headers = {"Content-Type": "application/json", **cfg["headers"]}
        req = urllib.request.Request(url, data=body, method=self.command, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                status, data, ctype = r.status, r.read(), r.headers.get("Content-Type", "application/json")
        except urllib.error.HTTPError as e:
            status, data, ctype = e.code, e.read(), e.headers.get("Content-Type", "application/json")
        except OSError as e:
            status = 502
            data = json.dumps({"error": {"code": "restaurant_unreachable",
                                         "message": f"Restaurant {key.upper()} is not reachable at {cfg['base']} ({e})"}}).encode()
            ctype = "application/json"
        self.send(status, data, ctype)

    def send(self, status, data, ctype):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    print(f"Restaurant UI on http://127.0.0.1:{PORT}  (pages: /a /b /c)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
