"""User portal: register and log in, then the restaurant UIs (A, B, C), the chat, and an admin tab.

Standard library only. Run:  python3 server.py   then open http://127.0.0.1:8200
- The FIRST user to register becomes the admin; everyone after is a normal user.
- Normal users see Restaurants and Chat. Admins also see the Admin tab with the list of registered users.
- Restaurant APIs and the chat app are reached only through the portal (after login).
Needs the restaurant APIs (8001-8003) and the chat app (CHAT_URL, default http://127.0.0.1:8010) running."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
PAGES = HERE / "pages"
UI_PAGE = HERE.parent / "ui" / "index.html"
PORT = int(os.getenv("PORTAL_PORT", "8200"))
DB = os.getenv("PORTAL_DB", str(HERE / "portal.sqlite"))
CHAT_URL = os.getenv("CHAT_URL", "http://127.0.0.1:8010")
SESSION_DAYS = 7
RESTAURANTS = {
    "a": {"base": os.getenv("A_URL", "http://127.0.0.1:8001"),
          "headers": {"X-API-Key": os.getenv("A_API_KEY", "restaurant-a-secret")}},
    "b": {"base": os.getenv("B_URL", "http://127.0.0.1:8002"),
          "headers": {"Authorization": "Bearer " + os.getenv("B_BEARER_TOKEN", "restaurant-b-secret")}},
    "c": {"base": os.getenv("C_URL", "http://127.0.0.1:8003"), "headers": {}},
}


def run(sql, args=(), fetch=False):
    with closing(sqlite3.connect(DB)) as cx, cx:
        cx.row_factory = sqlite3.Row
        cur = cx.execute(sql, args)
        return [dict(r) for r in cur.fetchall()] if fetch else cur.lastrowid


def init_db():
    run("""create table if not exists users(id integer primary key, username text unique not null,
           password_hash text not null, role text not null, created_at text not null)""")
    run("""create table if not exists sessions(token text primary key, user_id integer not null,
           created_at real not null)""")


def hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000).hex()


def check_pw(pw, stored):
    return hmac.compare_digest(hash_pw(pw, bytes.fromhex(stored.split("$")[0])), stored)


def user_for_token(token):
    if not token:
        return None
    rows = run("""select u.id, u.username, u.role, s.created_at from sessions s join users u on u.id = s.user_id
                  where s.token = ?""", (token,), fetch=True)
    if not rows or time.time() - rows[0]["created_at"] > SESSION_DAYS * 86400:
        return None
    return rows[0]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.route()

    def do_POST(self):
        self.route()

    def route(self):
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        self.user = user_for_token(cookie["sid"].value if "sid" in cookie else None)

        if path == "/":
            return self.page("app.html") if self.user else self.redirect("/login")
        if path in ("/login", "/register"):
            return self.redirect("/") if self.user else self.page("auth.html")
        if path == "/auth/register":
            return self.register()
        if path == "/auth/login":
            return self.login()
        if path == "/auth/logout":
            return self.logout()
        if path == "/auth/me":
            return self.json(200, self.user_info()) if self.user else self.json(401, {"error": "not logged in"})
        if path == "/portal/users":
            if not self.user or self.user["role"] != "admin":
                return self.json(403, {"error": "Admins only"})
            return self.json(200, {"users": run("select id, username, role, created_at from users order by id", fetch=True)})
        if path == "/admin" or path.startswith("/admin/"):
            if not self.user or self.user["role"] != "admin":
                return self.json(403, {"error": "Admins only"})
            return self.forward(CHAT_URL + self.path, {"X-Embedded": "1"})
        if path in ("/r/a", "/r/b", "/r/c"):
            return self.file(UI_PAGE, "text/html; charset=utf-8") if self.user else self.redirect("/login")
        if not self.user:
            return self.json(401, {"error": {"code": "not_logged_in", "message": "Please log in to the portal first"}})
        if path == "/chat-ui":
            return self.forward(CHAT_URL + "/")
        if path == "/chat":
            return self.forward(CHAT_URL + "/chat")
        if path.startswith("/api/") and path[5:6] in RESTAURANTS and path[6:7] == "/":
            cfg = RESTAURANTS[path[5:6]]
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            return self.forward(f"{cfg['base']}/{path[7:]}" + (f"?{query}" if query else ""), cfg["headers"])
        self.json(404, {"error": "Not found"})

    def user_info(self):
        return {"username": self.user["username"], "role": self.user["role"]}

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return {}

    def register(self):
        body = self.read_json()
        name, pw = str(body.get("username", "")).strip(), str(body.get("password", ""))
        if not re.fullmatch(r"[A-Za-z0-9_]{3,30}", name):
            return self.json(422, {"error": "Username: 3-30 letters, numbers or _"})
        if len(pw) < 6:
            return self.json(422, {"error": "Password must be at least 6 characters"})
        role = "user" if run("select id from users where role = 'admin' limit 1", fetch=True) else "admin"
        try:
            uid = run("insert into users(username, password_hash, role, created_at) values (?, ?, ?, datetime('now'))",
                      (name, hash_pw(pw), role))
        except sqlite3.IntegrityError:
            return self.json(409, {"error": f'The username "{name}" is already taken'})
        self.start_session(uid, name, role)

    def login(self):
        body = self.read_json()
        rows = run("select * from users where username = ?", (str(body.get("username", "")).strip(),), fetch=True)
        if not rows or not check_pw(str(body.get("password", "")), rows[0]["password_hash"]):
            return self.json(401, {"error": "Wrong username or password"})
        self.start_session(rows[0]["id"], rows[0]["username"], rows[0]["role"])

    def start_session(self, uid, name, role):
        token = secrets.token_urlsafe(32)
        run("insert into sessions(token, user_id, created_at) values (?, ?, ?)", (token, uid, time.time()))
        self.json(200, {"username": name, "role": role},
                  headers={"Set-Cookie": f"sid={token}; HttpOnly; Path=/; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}"})

    def logout(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        if "sid" in cookie:
            run("delete from sessions where token = ?", (cookie["sid"].value,))
        self.json(200, {"ok": True}, headers={"Set-Cookie": "sid=; Path=/; Max-Age=0"})

    def forward(self, url, headers=None):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        ctype_in = self.headers.get("Content-Type", "application/json")
        req = urllib.request.Request(url, data=body, method=self.command,
                                     headers={"Content-Type": ctype_in, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                status, data, ctype = r.status, r.read(), r.headers.get("Content-Type", "application/json")
        except urllib.error.HTTPError as e:
            status, data, ctype = e.code, e.read(), e.headers.get("Content-Type", "application/json")
        except OSError as e:
            status, ctype = 502, "application/json"
            data = json.dumps({"error": {"code": "unreachable", "message": f"Service not reachable at {url} ({e})"}}).encode()
        self.send(status, data, ctype, headers={"Cache-Control": "no-store"})

    def page(self, name):
        self.file(PAGES / name, "text/html; charset=utf-8")

    def file(self, path, ctype):
        self.send(200, Path(path).read_bytes(), ctype)

    def redirect(self, location):
        self.send(303, b"", "text/plain", headers={"Location": location})

    def json(self, status, obj, headers=None):
        self.send(status, json.dumps(obj).encode(), "application/json", headers)

    def send(self, status, data, ctype, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    init_db()
    print(f"Portal on http://127.0.0.1:{PORT}  (first registered user = admin)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
