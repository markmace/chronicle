"""The free text of the plan: a few lines for each week and day, kept as one readable Markdown note.
To-dos and events are not in it. They live in Apple Reminders and Google Calendar, and the page draws them in."""
import re
from datetime import date, timedelta

from . import config
from .config import JsonFile, UserError

PATH = "Plan.md"
HEAD = re.compile(r"^(?:## (Week) of|###(?: \w{3})?) (\d{4}-\d\d-\d\d)\s*$", re.M)


def sunday(day):
    return day - timedelta(days=(day.weekday() + 1) % 7)


def to_date(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        raise UserError(f"Can't read the date {text!r}. Use 2027-01-04.")


def parse(text):
    """(what stands before the first week, {(kind, date): text})"""
    heads, parts = list(HEAD.finditer(text)), {}
    for i, h in enumerate(heads):
        try:
            key = ("week" if h[1] else "day", date.fromisoformat(h[2]))
        except ValueError:
            continue
        body = text[h.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)].strip("\n")
        parts[key] = "\n".join(x for x in (parts.get(key), body) if x)
    return text[:heads[0].start()] if heads else text, parts


def build(before, parts):
    out = [before.strip("\n") or "# Plan"]
    for (kind, day), body in sorted(parts.items(), key=lambda x: (sunday(x[0][1]), x[0][0] == "day", x[0][1])):
        if body.strip():
            out.append((f"## Week of {day}" if kind == "week" else f"### {day:%a} {day}") + f"\n{body.strip(chr(10))}")
    return "\n\n".join(out) + "\n"


class Order:
    """The order someone gave a day: a list of ids for each date, with "text" for its free text. "someday" is a day here too."""

    def __init__(self):
        self.file = JsonFile(config.DATA / "order.json", {})

    def load(self):
        return self.file.load()

    def set(self, day, ids):
        if day != "someday":
            to_date(day)
        if not isinstance(ids, list) or len(ids) > 500 or not all(isinstance(i, str) and len(i) < 500 for i in ids):
            raise UserError("Give the order as a list of ids.")
        old = (config.now().date() - timedelta(days=90)).isoformat()
        with self.file.lock:
            kept = {d: x for d, x in self.file.load().items() if d == "someday" or d >= old}
            kept[day] = list(dict.fromkeys(ids))
            self.file.save(kept)
        return kept[day]


def arrange(ids, wanted):
    """ids as they stand, put into the order wanted. What that order doesn't know comes last."""
    place = {x: n for n, x in enumerate(wanted)}
    return sorted(ids, key=lambda x: place.get(x, len(place)))


class Plan:
    def __init__(self, notes):
        self.notes = notes
        self.order = Order()

    def texts(self):
        """The text of every week and day, or None if the notes can't be reached."""
        try:
            return parse(self.notes.read(PATH)["text"])[1]
        except UserError:
            return {} if self.notes.connected() else None

    def write(self, kind, day, text, old=None, append=False):
        """Set the text of one week or day. old is what the writer saw: if it is no longer that, nothing changes."""
        day = to_date(day)
        if kind not in ("week", "day"):
            raise UserError("Write to a 'week' or a 'day'.")
        key = (kind, sunday(day) if kind == "week" else day)

        def work():
            name, full = self.notes._path(PATH)
            before, parts = parse(full.read_text()) if full.is_file() else ("", {})
            now = parts.get(key, "")
            if not append and now.strip() != (old or "").strip():
                raise UserError("This text was changed somewhere else since you opened it. Read it again first.")
            parts[key] = f"{now}\n{text.strip()}".strip("\n") if append else text.strip("\n")
            full.write_text(build(before, parts))
            return parts[key]
        return self.notes._change(f"Plan for {'the week of ' if kind == 'week' else ''}{key[1]}", work)
