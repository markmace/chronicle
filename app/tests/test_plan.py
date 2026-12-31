from datetime import date, timedelta

import pytest
from conftest import ROOT, day, laptop, sh
from test_core import notes, tasks  # noqa: F401
from test_google import events  # noqa: F401

from chronicle import config
from chronicle.config import UserError
from chronicle.plan import PATH, Plan, build, parse, sunday
from chronicle.views import Views


def test_the_note_reads_back_the_same():
    text = "# Plan\nMy intro\n\n## Week of 2026-12-27\n~36 mi\n\n### Wed 2026-12-30\nLand 2:15\n\t- Delta\n\n### 2027-01-02\n#### My own heading\nx\n\n## Week of 2027-01-03\nM2 starts\n"
    before, parts = parse(text)
    assert parts["day", date(2026, 12, 30)] == "Land 2:15\n\t- Delta" and "#### My own heading" in parts["day", date(2027, 1, 2)]
    again = build(before, parts)
    assert again == text.replace("### 2027-01-02", "### Sat 2027-01-02") and build(*parse(again)) == again


def test_writing(notes):  # noqa: F811
    p = Plan(notes)
    p.write("day", "2027-01-06", "Second")
    p.write("week", "2027-01-06", "Theme")  # any day of the week will do
    p.write("day", "2027-01-04", "First")
    p.write("day", "2027-01-04", "and more", append=True)
    saved = sh("git", "show", f"main:{PATH}", cwd=ROOT / "remote.git")
    assert saved == "# Plan\n\n## Week of 2027-01-03\nTheme\n\n### Mon 2027-01-04\nFirst\nand more\n\n### Wed 2027-01-06\nSecond\n"
    laptop(PATH, saved.replace("Second", "Changed in Obsidian"))
    with pytest.raises(UserError, match="somewhere else"):
        p.write("day", "2027-01-06", "Mine", old="Second")
    p.write("day", "2027-01-04", "", old="First\nand more")  # another day is not in the way
    assert "First" not in sh("git", "show", f"main:{PATH}", cwd=ROOT / "remote.git")
    assert p.texts()["day", date(2027, 1, 6)] == "Changed in Obsidian"


def test_weeks(tasks, notes, events):  # noqa: F811
    views = Views(tasks, notes, events, Plan(notes))
    today = config.now().date()
    tasks.add([{"title": "Zebra first", "due": day(0)}, {"title": "Late", "due": day(-1)}, {"title": "Someday"}, {"title": "Alarm", "due": f"{day(0)}T09:00"}])
    done = tasks.add([{"title": "Was done", "due": day(0)}])[0]
    tasks.complete(done["id"])
    events.add("Trip", day(0), day(9))
    events.add("Party", f"{day(0)}T21:00", f"{day(1)}T01:00")
    tasks.add([{"title": x, "due": day(2)} for x in ("c", "a", "b")])
    r = views.weeks(weeks=3)
    assert [t["title"] for w in r["weeks"] for d in w["days"] if d["date"] == day(2) for t in d["tasks"]] == ["c", "a", "b"]
    assert r["weeks"][0]["start"] == sunday(today).isoformat() and all(len(w["days"]) == 7 for w in r["weeks"])
    now = next(d for w in r["weeks"] for d in w["days"] if d["date"] == today.isoformat())
    assert now["tasks"][0]["title"] == "Alarm" and {t["title"] for t in now["tasks"]} == {"Alarm", "Zebra first", "Was done"}
    assert [e["title"] for e in now["events"]] == ["Party"]
    assert [t["title"] for t in r["left_over"]] == ["Late"] and [t["title"] for t in r["someday"]] == ["Someday"]
    assert sum(any(e["title"] == "Trip" for e in w["long"]) for w in r["weeks"]) == (sunday(today + timedelta(days=9)) - sunday(today)).days // 7 + 1
    assert r["text_works"]


def test_day_order(tasks, notes, events):  # noqa: F811
    plan = Plan(notes)
    views = Views(tasks, notes, events, plan)
    a, b, c = (t["id"] for t in tasks.add([{"title": x, "due": day(3)} for x in "abc"]))
    find = lambda: next(d["order"] for w in views.weeks()["weeks"] for d in w["days"] if d["date"] == day(3))  # noqa: E731
    assert [x for x in find() if x in (a, b, c, "text")] == [a, b, c, "text"]
    plan.order.set(day(3), ["text", c, "gone", a])
    assert [x for x in find() if x in (a, b, c, "text")] == ["text", c, a, b]
    plan.order.set("2020-01-01", [a])
    plan.order.set("someday", [b])
    assert "2020-01-01" not in plan.order.load() and day(3) in plan.order.load()
    for bad in ("soon", None):
        with pytest.raises(UserError):
            plan.order.set(bad, [a])
