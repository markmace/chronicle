import pytest
from conftest import ROOT, day
from fake_google import STORE, put

from chronicle.config import UserError
from chronicle.events import Events


@pytest.fixture
def events():
    STORE.clear()
    (ROOT / "calendars.txt").write_text("General  google:me@gmail.com\nMy other one  google:other@gmail.com\nShared  google:ro@gmail.com\n")
    e = Events()
    e.google.journal.save([])
    return e


def titles(events, first=0, days=7):
    from datetime import date
    found, failed = events.between(date.fromisoformat(day(first)), days)
    assert failed == []
    return [e["title"] for e in found]


def test_both_accounts_show_and_change(events):
    a = events.add("Dinner #parents", f"{day(1)}T19:00", location="Sarma")
    b = events.add("Skiing", day(2), day(3), calendar="my other one")
    assert (a["calendar"], b["calendar"]) == ("General", "My other one") and a["tags"] == ["parents"]
    assert a["end"][11:16] == "20:00" and b["end"] == day(3) and not b["timed"]
    assert STORE["other@gmail.com", b["id"].split("/")[1]]["end"] == {"date": day(4)}  # Google's end is the day after
    assert titles(events) == ["Dinner #parents", "Skiing"]
    moved = events.update(b["id"], start=day(4))
    assert (moved["start"], moved["end"]) == (day(4), day(5))
    longer = events.update(a["id"], end=f"{day(1)}T22:30", title="Big dinner")
    assert longer["start"] == a["start"] and longer["end"][11:16] == "22:30"
    later = events.update(a["id"], start=f"{day(2)}T18:00")
    assert later["end"].startswith(f"{day(2)}T21:30")
    whole = events.update(a["id"], start=day(2))
    assert not whole["timed"] and whole["end"] == day(2)
    assert events.update(a["id"], start=f"{day(2)}T08:00")["timed"]


def test_a_trip_shows_on_every_day(events):
    from chronicle import server
    server.events.add("Japan", f"{day(1)}T09:00", f"{day(4)}T10:00")
    server.events.add("Late party", f"{day(1)}T21:00", f"{day(2)}T01:00")
    a = server.views.agenda(day(1), 5)["days"]
    assert [[e["title"] for e in d["events"]] for d in a] == [["Japan", "Late party"], ["Japan"], ["Japan"], ["Japan"], []]
    assert [e["title"] for e in server.views.agenda(day(3), 1)["days"][0]["events"]] == ["Japan"]


def test_undo(events):
    a = events.add("One", f"{day(1)}T19:00")
    events.update(a["id"], start=day(3), title="Two")
    events.google.undo()
    e = STORE["me@gmail.com", a["id"].split("/")[1]]
    assert e["summary"] == "One" and "dateTime" in e["start"] and "date" not in e["start"]
    events.delete(a["id"])
    assert titles(events) == []
    events.google.undo()
    assert titles(events) == ["One"]


def test_undo_leaves_a_newer_change_alone(events):
    a = events.add("One", f"{day(1)}T19:00")
    e = STORE["me@gmail.com", a["id"].split("/")[1]]
    put("me@gmail.com", {**e, "summary": "Changed on the phone"})
    with pytest.raises(UserError, match="changed somewhere else"):
        events.google.undo()


def test_what_may_not_be_changed(events):
    when = {"start": {"dateTime": f"{day(1)}T19:00:00-05:00"}, "end": {"dateTime": f"{day(1)}T20:00:00-05:00"}, "status": "confirmed"}
    put("me@gmail.com", {"id": "g", "summary": "With guests", "attendees": [{"self": True}, {"email": "x@y"}], **when})
    put("me@gmail.com", {"id": "m", "summary": "From Gmail", "eventType": "fromGmail", **when})
    put("ro@gmail.com", {"id": "r", "summary": "Read-only", **when})
    from datetime import date
    assert not any(e["editable"] for e in events.between(date.fromisoformat(day(0)), 7)[0])
    for uid in ("me@gmail.com/g", "me@gmail.com/m", "ro@gmail.com/r", "stranger@gmail.com/x", ""):
        with pytest.raises(UserError):
            events.delete(uid)
    with pytest.raises(UserError, match="share it with"):
        events.add("x", day(1), calendar="Shared")
    with pytest.raises(UserError, match="before it starts"):
        events.add("x", day(2), day(1))


def test_connect_command(events, capsys):
    from chronicle import connect
    (ROOT / "calendars.txt").write_text("# note\nOld  google:me@gmail.com\nHockey  https://x/y.ics\n")
    connect.main(["General=me@gmail.com", "Second=other@gmail.com"])
    assert capsys.readouterr().out.splitlines() == ["# note", "Hockey  https://x/y.ics", "General  google:me@gmail.com", "Second  google:other@gmail.com"]
    with pytest.raises(UserError, match="only for reading"):
        connect.main(["A=ro@gmail.com"])
    with pytest.raises(UserError, match="chronicle@test"):
        connect.main(["A=nobody@gmail.com"])


def test_undo_takes_the_latest_of_both_kinds(events):
    from chronicle import server
    server.tasks.add([{"title": "A reminder"}])
    server.events.add("An event", day(1))
    assert "An event" in server.undo()
    assert "A reminder" in server.undo()
