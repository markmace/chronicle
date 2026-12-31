"""Calendar events. A line in calendars.txt is "Name  google:ID" (read and write) or "Name  https://..." (a read-only iCal link)."""
import threading
import time
from datetime import datetime, timedelta

import httpx
import recurring_ical_events
from icalendar import Calendar

from . import config
from .config import UserError
from .google import Google
from .tasks import label, local, sort_key, tags_in


def finish(e):
    """Add what the page and assistants read. For whole days, end is the last day."""
    begin, end = e["_start"], e["_end"]
    timed = isinstance(begin, datetime)
    return {**e, "start": begin.isoformat(), "end": (end if timed else max(begin, end - timedelta(days=1))).isoformat(),
            "when": label(begin), "timed": timed, "tags": tags_in(e["title"], e["notes"])}


class Events:
    KEEP = 300  # seconds

    def __init__(self):
        self.lock, self.cache, self.google = threading.Lock(), {}, Google()

    def sources(self):
        try:
            lines = config.CALENDARS_FILE.read_text().splitlines()
        except (FileNotFoundError, PermissionError):
            return []
        pairs = [line.strip().rsplit(None, 1) for line in lines if line.strip() and not line.startswith("#")]
        return [(p[0], p[1]) for p in pairs if len(p) == 2 and p[1].startswith(("google:", "https://", "http://localhost"))]

    def writable(self):
        return {name: url[7:] for name, url in self.sources() if url.startswith("google:")}

    def _name(self, uid):
        return next((n for n, c in self.writable().items() if c == uid.rpartition("/")[0]), None)

    def add(self, title, start, end=None, calendar=None, location=None, notes=None):
        known = self.writable()
        if not known:
            raise UserError("No calendar is connected for changes yet.")
        name = next((n for n in known if n.lower() == calendar.lower()), None) if calendar else next(iter(known))
        if not name:
            raise UserError(f"There is no calendar {calendar!r} here. There are: {', '.join(known)}")
        return finish(self.google.add(name, known[name], title, start, end, location, notes))

    def update(self, uid, **change):
        return finish(self.google.update(self._connected(uid), uid, **change))

    def delete(self, uid):
        self._connected(uid)
        return self.google.delete(uid)

    def _connected(self, uid):
        name = self._name(uid)
        if not name:
            raise UserError("This event can't be changed here. Its calendar is connected read-only.")
        return name

    def _read(self, name, url, first, last):
        if url.startswith("google:"):
            return self.google.between(name, url[7:], first, last)
        hits = recurring_ical_events.of(self._calendar(url), skip_bad_series=True).between(first, last)
        return [{"id": "", "title": str(e.get("SUMMARY", "Busy")), "notes": str(e.get("DESCRIPTION", "")), "location": str(e.get("LOCATION", "")),
                 "calendar": name, "repeats": False, "link": "", "editable": False, "_start": local(e["DTSTART"].dt), "_end": local(e.end)}
                for e in hits if str(e.get("STATUS", "")).upper() != "CANCELLED"]

    def _calendar(self, url):
        with self.lock:
            at, cal = self.cache.get(url, (0, None))
            if cal is None or time.monotonic() - at > self.KEEP:
                r = httpx.get(url, timeout=20, follow_redirects=True)
                r.raise_for_status()
                cal = Calendar.from_ical(r.content)
                self.cache[url] = (time.monotonic(), cal)
            return cal

    def between(self, start, days):
        """(events, names of calendars that couldn't be read)"""
        first = datetime.combine(start, datetime.min.time(), config.tz())
        found, failed, seen = [], [], set()
        for name, url in self.sources():
            try:
                hits = self._read(name, url, first, first + timedelta(days=days))
            except Exception:
                failed.append(name)  # never the URL: it is a secret
                continue
            for e in hits:
                key = (e["title"], e["_start"].isoformat())
                if key not in seen:  # the same event can be in two calendars
                    seen.add(key)
                    found.append(finish(e))
        found.sort(key=lambda e: (sort_key(e["_start"]), e["title"]))
        return found, failed
