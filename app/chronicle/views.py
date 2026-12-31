"""One place that brings events, reminders and notes together. A view is only a saved filter."""
from datetime import date, datetime, timedelta

from . import config
from .config import UserError
from .plan import arrange, sunday, to_date
from .tasks import in_days, label, sort_key

WHEN = {"any", "today", "week", "month", "overdue", "undated"}
KINDS = {"events", "tasks", "notes"}


def clean(items):
    return [{k: v for k, v in i.items() if not k.startswith("_")} for i in items]


class Views:
    def __init__(self, tasks, notes, events, plan=None):
        self.tasks, self.notes, self.events, self.plan = tasks, notes, events, plan

    def agenda(self, start=None, days=7):
        """Days with their events and reminders, plus what is overdue and what has no date."""
        if not 1 <= days <= 62:
            raise UserError("Ask for 1 to 62 days.")
        try:
            first = date.fromisoformat(start) if start else config.now().date()
        except ValueError:
            raise UserError(f"Can't read the date {start!r}. Use 2027-01-04.")
        tasks = self.tasks.all()
        events, failed = self.events.between(first, days)
        out = []
        for n in range(days):
            day = first + timedelta(days=n)
            on = [e for e in events if self._covers(e, day, n == 0)]
            due = [t for t in tasks if in_days(t, day, 1)]
            out.append({"date": day.isoformat(), "label": label(day), "events": clean(on), "tasks": clean(due)})
        today = config.now().date()
        return {"timezone": config.timezone_name(), "today": today.isoformat(), "days": out,
                "overdue": clean(t for t in tasks if t["_due"] and self._date(t["_due"]) < min(first, today)),
                "undated": clean(t for t in tasks if not t["_due"]), "unreadable_calendars": failed}

    def weeks(self, start=None, weeks=3):
        """The plan: whole weeks from Sunday, with the text of each week and day, its events and its to-dos, done ones too."""
        if not 1 <= weeks <= 104:
            raise UserError("Ask for 1 to 104 weeks.")
        today = config.now().date()
        first = sunday(to_date(start) if start else today)
        tasks = self.tasks.all(include_done=True)
        tasks.sort(key=lambda t: (sort_key(t["_due"]) if t["timed"] else sort_key(None), t["_created"]))
        texts, order = self.plan.texts(), self.plan.order.load()
        events, failed = self.events.between(first, weeks * 7)
        long = [e for e in events if self._last(e) > self._date(e["_start"])]
        out = []
        for w in range(weeks):
            sun = first + timedelta(days=7 * w)
            days = []
            for day in (sun + timedelta(days=n) for n in range(7)):
                here = {"events": clean(e for e in events if e not in long and self._date(e["_start"]) == day),
                        "tasks": clean(t for t in tasks if in_days(t, day, 1) and (t["done"] or day >= today))}
                ids = [x["id"] or f"{x['title']} {x['start']}" for x in here["events"]] + [t["id"] for t in here["tasks"]] + ["text"]
                days.append({"date": day.isoformat(), "label": label(day), "text": (texts or {}).get(("day", day), ""), **here,
                             "order": arrange(ids, order.get(day.isoformat(), []))})
            out.append({"start": sun.isoformat(), "text": (texts or {}).get(("week", sun), ""), "days": days,
                        "long": clean(e for e in long if self._date(e["_start"]) <= sun + timedelta(days=6) and self._last(e) >= sun)})
        todo = [t for t in tasks if not t["done"]]
        someday = {t["id"]: t for t in todo if not t["_due"]}
        return {"timezone": config.timezone_name(), "today": today.isoformat(), "weeks": out, "text_works": texts is not None,
                "left_over": clean(t for t in todo if t["_due"] and self._date(t["_due"]) < today),
                "someday": clean(someday[i] for i in arrange(someday, order.get("someday", []))), "unreadable_calendars": failed}

    def _last(self, e):
        """The last day of an event that takes several days, else its first day: a late night isn't two days."""
        begin, end = e["_start"], e["_end"]
        if e["timed"]:
            return end.date() if end - begin >= timedelta(days=1) else begin.date()
        return max(begin, end - timedelta(days=1))

    @staticmethod
    def _date(d):
        return d.date() if isinstance(d, datetime) else d

    def _covers(self, e, day, first):
        begin, end = self._date(e["_start"]), self._date(e["_end"])
        if not e["timed"]:
            return begin <= day < max(end, begin + timedelta(days=1))
        if e["_end"] - e["_start"] >= timedelta(days=1):  # a trip: every day of it
            return begin <= day <= end
        return begin == day or (first and begin < day <= end)

    # --- saved views ---

    def saved(self):
        return config.settings.load().get("views", [])

    def save(self, name, tags=(), lists=(), text="", when="any", show=("tasks", "events", "notes")):
        name = name.strip()
        if not name:
            raise UserError("The view needs a name.")
        if when not in WHEN or not set(show) <= KINDS or not show:
            raise UserError(f"'when' is one of {sorted(WHEN)}; 'show' takes some of {sorted(KINDS)}.")
        view = {"name": name, "tags": [t.lstrip("#").lower() for t in tags], "lists": list(lists), "text": text, "when": when, "show": list(show)}
        with config.settings.lock:
            s = config.settings.load()
            old = s.get("views", [])
            at = next((i for i, v in enumerate(old) if v["name"].lower() == name.lower()), None)
            if at is None:
                old.append(view)
            else:
                old[at] = view
            config.settings.save({**s, "views": old})
        return view

    def remove(self, name):
        with config.settings.lock:
            s = config.settings.load()
            left = [v for v in s.get("views", []) if v["name"].lower() != name.lower()]
            if len(left) == len(s.get("views", [])):
                raise UserError(f"There is no view called {name!r}.")
            config.settings.save({**s, "views": left})

    def open(self, name):
        view = next((v for v in self.saved() if v["name"].lower() == name.lower()), None)
        if not view:
            raise UserError(f"There is no view called {name!r}.")
        return {"view": view, **self.find(**{k: view[k] for k in ("tags", "lists", "text", "when", "show")})}

    def find(self, tags=(), lists=(), text="", when="any", show=("tasks", "events", "notes"), include_done=False):
        if when not in WHEN:
            raise UserError(f"'when' is one of {sorted(WHEN)}.")
        tags, words = {t.lstrip("#").lower() for t in tags}, text.lower().split()
        lists, today = {x.lower() for x in lists}, config.now().date()
        days = {"today": 1, "week": 7, "month": 31}.get(when)
        result = {"tasks": [], "events": [], "notes": [], "unreadable_calendars": []}

        def matches(item, *fields):
            low = " ".join(fields).lower()
            return tags <= set(item["tags"]) and all(w in low for w in words)
        if "tasks" in show:
            def right_time(t):
                if days:  # what is overdue still needs doing today
                    return t["_due"] is not None and self._date(t["_due"]) < today + timedelta(days=days)
                return {"overdue": t["_due"] is not None and self._date(t["_due"]) < today,
                        "undated": t["_due"] is None}.get(when, True)
            result["tasks"] = clean(t for t in self.tasks.all(include_done) if matches(t, t["title"], t["notes"])
                                    and (not lists or t["list"].lower() in lists) and right_time(t))
        # A filter by list is about reminders, and events and notes have no "overdue"
        if "events" in show and not lists and when not in ("overdue", "undated") and (tags or words or days):
            found, result["unreadable_calendars"] = self.events.between(today, days or 180)
            result["events"] = clean(e for e in found if matches(e, e["title"], e["location"]))[:100]
        if "notes" in show and not lists and when == "any" and (tags or words):
            try:
                if words:
                    hits = self.notes.search(text, 200)
                else:
                    hits = [{**n, "lines": []} for n in self.notes.tagged()]
                result["notes"] = [h for h in hits if tags <= set(h["tags"])][:50]
            except UserError:
                pass  # notes not connected: show the rest
        return result
