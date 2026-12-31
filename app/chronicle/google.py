"""Google Calendar, read and write, as a service account that the person shared their calendars with.
That works the same for any number of Google accounts, and the server never holds a Google password."""
import json
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from urllib.parse import quote

import httpx
import jwt

from . import config
from .config import JsonFile, UserError
from .tasks import local, parse_due

SCOPE = "https://www.googleapis.com/auth/calendar.events"


def span(start, end):
    """What the person means by start and end, as Google's fields. For whole days, end is the last day."""
    begin = parse_due(start)
    timed = isinstance(begin, datetime)
    finish = parse_due(end) if end else begin + timedelta(hours=1) if timed else begin
    if isinstance(finish, datetime) != timed:
        raise UserError("Give start and end both as days or both as times.")
    if finish < begin:
        raise UserError("The event ends before it starts.")
    if timed:
        zone = config.timezone_name()
        return [{"dateTime": d.isoformat(), "timeZone": zone, "date": None} for d in (begin, finish)]
    return [{"date": d.isoformat(), "dateTime": None, "timeZone": None} for d in (begin, finish + timedelta(days=1))]


def moment(value):
    return local(datetime.fromisoformat(value["dateTime"])) if value.get("dateTime") else date.fromisoformat(value["date"])


class Google:
    KEEP = 60  # seconds

    def __init__(self):
        self.lock, self.token, self.expires, self.cache = threading.RLock(), None, 0, {}
        self.journal = JsonFile(config.DATA / "events_undo.json", [])

    def _key(self):
        try:
            return json.loads(config.GOOGLE_KEY.read_text())
        except (OSError, ValueError):
            raise UserError("Google isn't connected: the server has no readable keys/google.json.")

    def _sign_in(self):
        with self.lock:
            if not self.token or time.time() > self.expires - 60:
                key, now = self._key(), int(time.time())
                claim = {"iss": key["client_email"], "scope": SCOPE, "aud": key["token_uri"], "iat": now, "exp": now + 3600}
                r = httpx.post(key["token_uri"], timeout=20, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                                                  "assertion": jwt.encode(claim, key["private_key"], "RS256")})
                if r.status_code != 200:
                    raise UserError("Google refused the server's key.")
                self.token, self.expires = r.json()["access_token"], now + r.json().get("expires_in", 3600)
            return self.token

    def _call(self, method, calendar, path="", etag=None, **kw):
        url = f"{config.GOOGLE_API}/calendars/{quote(calendar, safe='')}/events{'/' + quote(path, safe='') if path else ''}"
        head = {"Authorization": f"Bearer {self._sign_in()}", **({"If-Match": etag} if etag else {})}
        try:
            r = httpx.request(method, url, headers=head, timeout=20, **kw)
        except httpx.HTTPError:
            raise UserError("Google Calendar didn't answer. Look at the calendar before you try again.")
        if r.status_code == 412:
            raise UserError("That event has just changed somewhere else. Look at it again first.")
        if r.status_code in (403, 404):
            raise UserError(f"Google doesn't allow that. If the calendar isn't shared with {self._key()['client_email']} yet, "
                            'share it with "Make changes to events".')
        if r.status_code == 410:
            raise UserError("That event was already deleted.")
        if r.status_code >= 400:
            raise UserError(f"Google Calendar refused that (error {r.status_code}).")
        return r.json() if r.content else {}

    def between(self, name, calendar, first, last):
        key = (calendar, first.isoformat(), last.isoformat())
        with self.lock:
            at, found = self.cache.get(key, (0, None))
        if found is None or time.monotonic() - at > self.KEEP:
            found, page = [], None
            while True:
                r = self._call("GET", calendar, params={"timeMin": first.isoformat(), "timeMax": last.isoformat(), "singleEvents": "true",
                                                        "maxResults": 2500, **({"pageToken": page} if page else {})})
                found += [(e, r.get("accessRole")) for e in r.get("items", [])]
                page = r.get("nextPageToken")
                if not page:
                    break
            with self.lock:
                if len(self.cache) > 50:
                    self.cache.clear()
                self.cache[key] = (time.monotonic(), found)
        return [self._item(name, calendar, e, role) for e, role in found if e.get("status") != "cancelled" and "start" in e]

    @staticmethod
    def _item(name, calendar, e, role="writer"):
        guests = any(not a.get("self") for a in e.get("attendees", []))
        return {"id": f"{calendar}/{e['id']}", "title": e.get("summary") or "Busy", "notes": e.get("description", ""), "location": e.get("location", ""),
                "calendar": name, "repeats": "recurringEventId" in e or "recurrence" in e, "link": e.get("htmlLink", ""),
                "editable": role in ("writer", "owner") and e.get("eventType", "default") == "default" and not guests,
                "_start": moment(e["start"]), "_end": moment(e["end"])}

    def _find(self, uid):
        calendar, _, eid = uid.rpartition("/")
        if not calendar:
            raise UserError("This event can't be changed here. Its calendar is connected read-only.")
        e = self._call("GET", calendar, eid)
        if e.get("status") == "cancelled":
            raise UserError("That event was already deleted.")
        if not self._item("", calendar, e)["editable"]:
            raise UserError("This event has guests or comes from Gmail. Change it in Google Calendar.")
        return calendar, e

    def _done(self, action, calendar, e, before=None):
        with self.lock, self.journal.lock:
            self.cache.clear()
            log = self.journal.load()
            log.append({"at": config.now().isoformat(), "action": action, "title": e.get("summary", ""), "calendar": calendar,
                        "id": e["id"], "etag": e.get("etag"), "before": before})
            self.journal.save(log[-100:])

    def add(self, name, calendar, title, start, end=None, location=None, notes=None):
        if not title.strip():
            raise UserError("The event needs a title.")
        begin, finish = span(start, end)
        body = {"id": uuid.uuid4().hex, "summary": title.strip(), "start": begin, "end": finish,
                **({"location": location} if location else {}), **({"description": notes} if notes else {})}
        e = self._call("POST", calendar, json=body)
        self._done("add", calendar, e)
        return self._item(name, calendar, e)

    def update(self, name, uid, title=None, start=None, end=None, location=None, notes=None):
        calendar, e = self._find(uid)
        change = {k: v for k, v in (("summary", title), ("location", location), ("description", notes)) if v is not None}
        if title is not None and not title.strip():
            raise UserError("The event needs a title.")
        if start is not None or end is not None:
            a, b = moment(e["start"]), moment(e["end"])
            if start is not None and end is None:  # moved: keep its length
                new = parse_due(start)
                if isinstance(new, datetime) == isinstance(a, datetime):
                    end = (new + (b - a) - timedelta(days=0 if isinstance(a, datetime) else 1)).isoformat()
            change["start"], change["end"] = span(start if start is not None else a.isoformat(), end)
        if not change:
            return self._item(name, calendar, e)
        blank = {"date": None, "dateTime": None, "timeZone": None}
        before = {k: {**blank, **e[k]} if k in ("start", "end") else e.get(k, "") for k in change}
        after = self._call("PATCH", calendar, e["id"], etag=e["etag"], json=change)
        self._done("change", calendar, after, before)
        return self._item(name, calendar, after)

    def delete(self, uid):
        calendar, e = self._find(uid)
        self._call("DELETE", calendar, e["id"], etag=e["etag"])
        gone = self._call("GET", calendar, e["id"])
        self._done("delete", calendar, {**e, "etag": gone.get("etag")}, {"status": "confirmed"})
        return e.get("summary", "")

    def undo(self):
        with self.lock, self.journal.lock:
            log = self.journal.load()
            if not log:
                raise UserError("There is nothing to undo.")
            s = log[-1]
            if s["before"] is None:
                self._call("DELETE", s["calendar"], s["id"], etag=s["etag"])
            else:
                self._call("PATCH", s["calendar"], s["id"], etag=s["etag"], json=s["before"])
            self.journal.save(log[:-1])
            self.cache.clear()
            return f"Undid: {s['action']} {s['title']!r}"
