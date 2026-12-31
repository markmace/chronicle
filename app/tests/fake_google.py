"""Enough of Google Calendar's API to test against: etags, date/dateTime rules, cancelled events, sharing."""
import http.server
import itertools
import json
from urllib.parse import parse_qs, unquote, urlparse

import jwt

SHARED = {"me@gmail.com": "writer", "other@gmail.com": "writer", "ro@gmail.com": "reader"}
STORE, COUNT = {}, itertools.count(1)


def put(cal, e):
    for k in ("start", "end"):
        e[k] = {a: b for a, b in e[k].items() if b is not None}
        if ("date" in e[k]) == ("dateTime" in e[k]):
            return None
    if ("date" in e["start"]) != ("date" in e["end"]):
        return None
    e["etag"] = f'"{next(COUNT)}"'
    STORE[cal, e["id"]] = e
    return e


class Handler(http.server.BaseHTTPRequestHandler):
    public = None

    def log_message(self, *a):
        pass

    def reply(self, code, body=None):
        data = json.dumps(body).encode() if body is not None else b""
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_all(self):
        url = urlparse(self.path)
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if url.path == "/token":
            claim = jwt.decode(parse_qs(raw)["assertion"][0], self.public, ["RS256"], audience=f"http://127.0.0.1:{self.server.server_port}/token")
            assert claim["iss"] == "chronicle@test" and "calendar.events" in claim["scope"]
            return self.reply(200, {"access_token": "T", "expires_in": 3600})
        if self.headers["Authorization"] != "Bearer T":
            return self.reply(401)
        parts = [unquote(p) for p in url.path.split("/")[1:]]  # calendars, ID, events, EVENT
        cal, eid = parts[1], parts[3] if len(parts) > 3 else None
        if cal not in SHARED:
            return self.reply(404)
        if not eid and self.command == "GET":
            q = parse_qs(url.query)
            items = [e for (c, _), e in STORE.items() if c == cal and e["status"] != "cancelled"]
            at = int(q.get("pageToken", ["0"])[0])
            return self.reply(200, {"accessRole": SHARED[cal], "items": items[at:at + 1], **({"nextPageToken": str(at + 1)} if at + 1 < len(items) else {})})
        if self.command != "GET" and SHARED[cal] != "writer":
            return self.reply(403)
        body = json.loads(raw) if raw else {}
        if not eid:
            e = put(cal, {"status": "confirmed", **body})
            return self.reply(200, e) if e else self.reply(400)
        old = STORE.get((cal, eid))
        if not old:
            return self.reply(404)
        if self.command == "GET":
            return self.reply(200, old)
        if self.headers["If-Match"] and self.headers["If-Match"] != old["etag"]:
            return self.reply(412)
        if self.command == "DELETE":
            if old["status"] == "cancelled":
                return self.reply(410)
            put(cal, {**old, "status": "cancelled"})
            return self.reply(204)
        e = put(cal, {**old, **{k: {**old[k], **v} if isinstance(v, dict) else v for k, v in body.items()}})
        return self.reply(200, e) if e else self.reply(400)

    do_GET = do_POST = do_PATCH = do_DELETE = handle_all
