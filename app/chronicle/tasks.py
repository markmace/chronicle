"""Reminders, kept as standard to-dos on the CalDAV server that Apple Reminders syncs with."""
import re
import threading
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import unquote
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import httpx
from icalendar import Alarm, Calendar, Todo

from . import config
from .config import JsonFile, UserError

D, C = "{DAV:}", "{urn:ietf:params:xml:ns:caldav}"
TAG = re.compile(r"(?<![\w#/&])#([A-Za-z][\w-]*)")
PRIORITY = {"none": 0, "high": 1, "medium": 5, "low": 9}


def tags_in(*texts):
    return sorted({t.lower() for text in texts for t in TAG.findall(text or "")})


def parse_due(text, tz_name=None):
    """'2027-01-04' is a day, '2027-01-04T09:00' a time in tz_name (or the current zone)."""
    text = text.strip()
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            return date.fromisoformat(text)
        value = datetime.fromisoformat(text)
        zone = ZoneInfo(tz_name) if tz_name else config.tz()
    except Exception:
        raise UserError(f"Can't read the date {text!r} (zone {tz_name}). Use 2027-01-04 or 2027-01-04T09:00.")
    return value.replace(tzinfo=zone) if value.tzinfo is None else value.astimezone(zone)


def local(value):
    """A calendar value as a date, or as a time in the current zone. A time with no zone means 'wherever I am'."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=config.tz()) if value.tzinfo is None else value.astimezone(config.tz())
    return value


def label(value):
    if value is None:
        return ""
    text = f"{value:%a %b} {value.day}"
    if value.year != config.now().year:
        text += f", {value.year}"
    return text + (f", {value:%I:%M %p}".replace(", 0", ", ") if isinstance(value, datetime) else "")


def sort_key(value):
    """Order days and times together; a whole day comes before its times."""
    if value is None:
        return datetime.max.replace(tzinfo=timezone.utc)
    if isinstance(value, datetime):
        return value
    return datetime.combine(value, time.min, config.tz())


class Tasks:
    def __init__(self):
        self.http = httpx.Client(base_url=config.CAL_URL, auth=(config.CAL_USER, config.CAL_PASSWORD), timeout=20)
        self.journal = JsonFile(config.DATA / "undo.json", [])
        self.lock = threading.RLock()

    # --- talking to the server ---

    def _call(self, method, path, body=None, ok=(200, 201, 204, 207), **headers):
        kind = "text/calendar; charset=utf-8" if method == "PUT" else "application/xml; charset=utf-8"
        head = {k.replace("_", "-"): v for k, v in headers.items()}
        if body is not None:
            head["Content-Type"] = kind
        try:
            r = self.http.request(method, path, content=body, headers=head)
        except httpx.HTTPError:
            raise UserError("The reminders server isn't answering. Nothing was changed.")
        if r.status_code == 412:
            raise UserError("That reminder was just changed somewhere else. Look at it again, then retry.")
        if r.status_code not in ok:
            raise UserError(f"The reminders server refused that ({r.status_code}). Nothing was changed.")
        return r

    def _report(self, path, body):
        r = self._call("REPORT", path, body, Depth="1")
        for item in ET.fromstring(r.content).iter(D + "response"):
            data = item.find(f".//{C}calendar-data")
            if data is not None and data.text:
                yield unquote(item.find(D + "href").text), item.find(f".//{D}getetag").text, data.text

    def lists(self):
        body = ('<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><prop><resourcetype/><displayname/>'
                '<C:supported-calendar-component-set/></prop></propfind>')
        root = ET.fromstring(self._call("PROPFIND", f"/{config.CAL_USER}/", body, Depth="1").content)
        found = []
        for r in root.iter(D + "response"):
            comps = {c.get("name") for c in r.iter(C + "comp")}
            if r.find(f".//{C}calendar") is None or (comps and "VTODO" not in comps):
                continue
            href = unquote(r.find(D + "href").text)
            name = r.findtext(f".//{D}displayname") or href.strip("/").rsplit("/", 1)[-1]
            # A calendar that takes both kinds is an events calendar unless it is the only choice
            found.append({"name": name, "path": href, "tasks_only": comps == {"VTODO"}})
        found.sort(key=lambda x: (not x["tasks_only"], x["name"].lower()))
        return found

    def create_list(self, name):
        name = name.strip()
        if not name:
            raise UserError("The list needs a name.")
        if any(x["name"].lower() == name.lower() for x in self.lists()):
            raise UserError(f"There is already a list called {name!r}.")
        path = f"/{config.CAL_USER}/{uuid.uuid4()}/"
        self.make_collection(path, name)
        return name

    def make_collection(self, path, name):
        self._call("MKCALENDAR", path, f'<?xml version="1.0" encoding="utf-8"?><C:mkcalendar xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
                   f'<set><prop><displayname>{escape(name)}</displayname><C:supported-calendar-component-set>'
                   f'<C:comp name="VTODO"/></C:supported-calendar-component-set></prop></set></C:mkcalendar>')

    def _list(self, name):
        lists = self.lists()
        if not lists:
            raise UserError("There are no reminder lists yet. Create one first.")
        if not name:
            chosen = config.settings.load().get("default_list")
            return next((x for x in lists if x["name"] == chosen), lists[0])
        for x in lists:
            if x["name"].lower() == name.strip().lower():
                return x
        raise UserError(f"No list called {name!r}. There are: {', '.join(x['name'] for x in lists)}.")

    # --- reading ---

    def raw(self):
        """Every to-do as (list, href, etag, text)."""
        query = ('<C:calendar-query xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><prop><getetag/><C:calendar-data/></prop>'
                 '<C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VTODO"/></C:comp-filter></C:filter></C:calendar-query>')
        for lst in self.lists():
            for href, etag, text in self._report(lst["path"], query):
                yield lst, href, etag, text

    def all(self, include_done=False):
        items = []
        for lst, href, etag, text in self.raw():
            try:
                item = self._item(lst, text)
            except Exception:
                continue  # one unreadable item must not hide the rest
            if item and (include_done or not item["done"]):
                items.append(item)
        items.sort(key=lambda i: (sort_key(i["_due"]), i["title"].lower()))
        return items

    @staticmethod
    def _todo(cal):
        return next((c for c in cal.walk("VTODO") if "RECURRENCE-ID" not in c), None)

    def _item(self, lst, text):
        t = self._todo(Calendar.from_ical(text))
        if t is None:
            return None
        due = local(t["DUE"].dt) if "DUE" in t else local(t["DTSTART"].dt) if "DTSTART" in t else None
        title, notes = str(t.get("SUMMARY", "Untitled")), str(t.get("DESCRIPTION", ""))
        done = str(t.get("STATUS", "")).upper() == "COMPLETED" or "COMPLETED" in t
        rank = int(t.get("PRIORITY", 0) or 0)
        return {"id": str(t.get("UID")), "title": title, "notes": notes, "list": lst["name"], "done": done,
                "due": due.isoformat() if due else None, "due_label": label(due), "timed": isinstance(due, datetime),
                "completed": local(t["COMPLETED"].dt).isoformat() if "COMPLETED" in t else None,
                "priority": "none" if not rank else "high" if rank < 5 else "medium" if rank == 5 else "low",
                "repeats": "RRULE" in t, "tags": tags_in(title, notes), "_due": due,
                "_created": float(t["X-CHRONICLE-ORDER"]) if re.fullmatch(r"\d+\.\d+", str(t.get("X-CHRONICLE-ORDER", ""))) else t["CREATED"].dt.timestamp() if "CREATED" in t and isinstance(t["CREATED"].dt, datetime) else 0}

    def _find(self, uid):
        for lst, href, etag, text in self.raw():
            cal = Calendar.from_ical(text)
            t = self._todo(cal)
            if t is not None and str(t.get("UID")) == uid:
                return lst, href, etag, text, cal, t
        raise UserError(f"No reminder with the id {uid}. It may have been deleted. Search again for the current id.")

    # --- changing ---

    def _put(self, href, cal, etag=None):
        now = datetime.now(timezone.utc)
        t = self._todo(cal)
        for key in ("DTSTAMP", "LAST-MODIFIED"):
            t.pop(key, None)
            t.add(key.lower(), now)
        cal.add_missing_timezones()
        head = {"If_Match": etag} if etag else {"If_None_Match": "*"}
        return self._call("PUT", href, cal.to_ical(), **head).headers.get("ETag")

    def _record(self, action, title, steps):
        """steps: what to put back, as [{href, before (text or None), after (etag or None)}]."""
        with self.journal.lock:
            log = self.journal.load()
            log.append({"at": config.now().isoformat(), "action": action, "title": title, "steps": steps})
            self.journal.save(log[-200:])

    def _set_due(self, t, due):
        for key in ("DUE", "DTSTART", "DURATION"):
            t.pop(key, None)
        # Drop the old time alerts, keep an alert for a place
        t.subcomponents = [a for a in t.subcomponents if a.name != "VALARM" or "X-APPLE-PROXIMITY" in a]
        if due is None:
            return
        t.add("due", due)
        if isinstance(due, datetime):
            alarm = Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add("description", str(t.get("SUMMARY", "Reminder")))
            alarm.add("trigger", due.astimezone(timezone.utc))
            t.add_component(alarm)

    @staticmethod
    def _set(t, key, value):
        t.pop(key, None)
        if value not in (None, ""):
            t.add(key.lower(), value)

    def _check(self, title=None, priority=None):
        if title is not None and not title.strip():
            raise UserError("The reminder needs a title.")
        if priority is not None and priority not in PRIORITY:
            raise UserError("Priority is one of none, low, medium, high.")

    def add(self, items):
        """Add several at once. Everything is checked before anything is written.
        One that is already open with the same title and date is returned, not added again."""
        ready, lists = [], {}
        for i in items:
            self._check(i.get("title") or "", i.get("priority") or "none")
            name = i.get("list") or ""
            lists[name] = lists.get(name) or self._list(name)
            ready.append((i, lists[name], parse_due(i["due"], i.get("timezone")) if i.get("due") else None))
        made, steps = [], []
        with self.lock:
            existing = {(x["title"].casefold(), str(x["_due"])): x for x in self.all()}
            try:
                for i, lst, due in ready:
                    same = existing.get((i["title"].strip().casefold(), str(due)))
                    if same:
                        made.append({**same, "already_there": True})
                        continue
                    uid = str(uuid.uuid4()).upper()
                    cal, t = Calendar(), Todo()
                    cal.add("version", "2.0")
                    cal.add("prodid", "-//Chronicle//EN")
                    t.add("uid", uid)
                    t.add("created", datetime.now(timezone.utc))
                    t.add("x-chronicle-order", f"{datetime.now().timestamp():.6f}")  # CREATED only has whole seconds
                    t.add("summary", i["title"].strip())
                    t.add("status", "NEEDS-ACTION")
                    self._set(t, "DESCRIPTION", i.get("notes"))
                    self._set(t, "PRIORITY", PRIORITY[i.get("priority") or "none"] or None)
                    self._set_due(t, due)
                    cal.add_component(t)
                    href = f"{lst['path']}{uid}.ics"
                    steps.append({"href": href, "before": None, "after": self._put(href, cal)})
                    made.append(self._item(lst, cal.to_ical()))
            finally:
                if steps:
                    self._record("add", f"{len(steps)} reminders" if len(steps) > 1 else made[0]["title"], steps)
        return made

    def update(self, uid, title=None, due=None, notes=None, list=None, priority=None, timezone=None):
        self._check(title, priority)
        with self.lock:
            lst, href, etag, before, cal, t = self._find(uid)
            if title is not None:
                self._set(t, "SUMMARY", title.strip())
            if notes is not None:
                self._set(t, "DESCRIPTION", notes)
            if priority is not None:
                self._set(t, "PRIORITY", PRIORITY[priority] or None)
            if due is not None:
                if "RRULE" in t:
                    raise UserError("This reminder repeats, so change its date in Apple Reminders.")
                self._set_due(t, parse_due(due, timezone) if due else None)
            target = self._list(list) if list else lst
            if target["path"] != lst["path"]:
                # Write the new copy first, so that a failure never loses the reminder
                new = f"{target['path']}{href.rsplit('/', 1)[-1]}"
                steps = [{"href": new, "before": None, "after": self._put(new, cal)}]
                self._call("DELETE", href, If_Match=etag)
                steps.append({"href": href, "before": before, "after": None})
            else:
                steps = [{"href": href, "before": before, "after": self._put(href, cal, etag)}]
            item = self._item(target, cal.to_ical())
            self._record("change", item["title"], steps)
            return item

    def complete(self, uid, done=True):
        with self.lock:
            lst, href, etag, before, cal, t = self._find(uid)
            if "RRULE" in t:
                raise UserError("This reminder repeats, so tick it off in Apple Reminders. That sets up the next one correctly.")
            for key in ("STATUS", "COMPLETED", "PERCENT-COMPLETE"):
                t.pop(key, None)
            t.add("status", "COMPLETED" if done else "NEEDS-ACTION")
            if done:
                t.add("completed", datetime.now(timezone.utc))
                t.add("percent-complete", 100)
            after = self._put(href, cal, etag)
            item = self._item(lst, cal.to_ical())
            self._record("tick off" if done else "reopen", item["title"], [{"href": href, "before": before, "after": after}])
            return item

    def delete(self, uid):
        with self.lock:
            lst, href, etag, before, cal, t = self._find(uid)
            self._call("DELETE", href, If_Match=etag)
            title = str(t.get("SUMMARY", "Untitled"))
            self._record("delete", title, [{"href": href, "before": before, "after": None}])
            return title

    def undo(self):
        """Put back the last change made here. Refuses if a device has changed the item since."""
        with self.lock, self.journal.lock:
            log = self.journal.load()
            if not log:
                raise UserError("There is nothing to undo.")
            last = log[-1]
            for s in last["steps"]:
                r = self._call("GET", s["href"], ok=(200, 404))
                current = r.headers.get("ETag") if r.status_code == 200 else None
                if current != s["after"]:
                    raise UserError(f"{last['title']!r} has changed since then (maybe on your phone), so I left it alone.")
            for s in reversed(last["steps"]):
                if s["before"] is None:
                    self._call("DELETE", s["href"], If_Match=s["after"])
                else:
                    head = {"If_Match": s["after"]} if s["after"] else {"If_None_Match": "*"}
                    self._call("PUT", s["href"], s["before"].encode(), **head)
            self.journal.save(log[:-1])
            return f"Undid: {last['action']} {last['title']!r}"


def in_days(item, start, days):
    """Is the item's date within `days` days of the date `start`?"""
    d = item["_due"]
    if d is None:
        return False
    d = d.date() if isinstance(d, datetime) else d
    return start <= d < start + timedelta(days=days)
