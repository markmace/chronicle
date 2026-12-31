from datetime import timedelta

import pytest
from conftest import ICS, ROOT, laptop, sh

from chronicle import backup, config
from chronicle.config import UserError
from chronicle.events import Events
from chronicle.notes import Notes
from chronicle.tasks import Tasks, tags_in
from chronicle.views import Views


@pytest.fixture
def tasks():
    t = Tasks()
    for i in t.all(include_done=True):
        t.delete(i["id"])
    return t


@pytest.fixture
def notes():
    return Notes()


def raw(tasks, uid):
    return tasks._find(uid)[3]


def day(n):
    return (config.now().date() + timedelta(days=n)).isoformat()


# --- reminders ---

def test_time_is_saved_in_its_zone_with_an_alert(tasks):
    t = tasks.add([{"title": "Call plumber #home", "due": "2027-01-04T09:00"}])[0]
    text = raw(tasks, t["id"])
    assert "DUE;TZID=America/New_York:20270104T090000" in text
    assert "BEGIN:VTIMEZONE" in text and "BEGIN:VALARM" in text and "20270104T140000Z" in text
    assert t["due_label"] == "Mon Jan 4, 2027, 9:00 AM" or t["due_label"] == "Mon Jan 4, 9:00 AM"
    assert t["tags"] == ["home"]


def test_travel(tasks):
    t = tasks.add([{"title": "Ramen", "due": "2027-01-22T19:00", "timezone": "Asia/Tokyo"}])[0]
    assert "DUE;TZID=Asia/Tokyo:20270122T190000" in raw(tasks, t["id"])
    assert t["due"] == "2027-01-22T05:00:00-05:00"  # the same moment, seen from New York
    config.set_timezone("Asia/Tokyo")
    try:
        assert tasks.all()[0]["due"] == "2027-01-22T19:00:00+09:00"
    finally:
        config.set_timezone("America/New_York")


def test_day_without_time_has_no_alert(tasks):
    t = tasks.add([{"title": "Mail cards", "due": "2027-01-04"}])[0]
    text = raw(tasks, t["id"])
    assert "DUE;VALUE=DATE:20270104" in text and "VALARM" not in text


def test_batch_is_checked_before_anything_is_written(tasks):
    with pytest.raises(UserError):
        tasks.add([{"title": "ok"}, {"title": "bad", "due": "tomorrow"}])
    assert tasks.all() == []


def test_the_same_reminder_is_not_added_twice(tasks):
    week = [{"title": "Run", "due": "2027-01-04"}, {"title": "ID", "due": "2027-01-04T07:30"}, {"title": "Someday"}]
    tasks.add(week)
    again = tasks.add([*week, {"title": "run", "due": "2027-01-05"}])
    assert [x.get("already_there", False) for x in again] == [True, True, True, False]
    assert len(tasks.all()) == 4
    tasks.undo()  # takes back only the one that was new
    assert len(tasks.all()) == 3


def test_batch_undo(tasks):
    tasks.add([{"title": "a"}, {"title": "b"}])
    tasks.undo()
    assert tasks.all() == []


def test_change_keeps_what_apple_wrote(tasks):
    lst = tasks.lists()[0]
    tasks.http.put(f"{lst['path']}apple.ics", headers={"Content-Type": "text/calendar"}, content="\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Apple Inc.//iOS 26//EN", "BEGIN:VTODO", "UID:APPLE1", "DTSTAMP:20261230T000000Z",
        "SUMMARY:From iPhone", "X-APPLE-SORT-ORDER:42", "DUE;TZID=America/New_York:20270104T090000", "DTSTART;TZID=America/New_York:20270104T090000",
        "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:x", "TRIGGER:-PT0S", "X-WR-ALARMUID:1", "END:VALARM",
        "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:place", "TRIGGER;VALUE=DATE-TIME:19760401T005545Z", "X-APPLE-PROXIMITY:ARRIVE", "END:VALARM",
        "END:VTODO", "END:VCALENDAR", ""])).raise_for_status()
    tasks.update("APPLE1", title="Renamed")
    assert "X-APPLE-SORT-ORDER:42" in raw(tasks, "APPLE1") and raw(tasks, "APPLE1").count("BEGIN:VALARM") == 2
    moved = tasks.update("APPLE1", due="2027-01-05T10:00")
    text = raw(tasks, "APPLE1")
    assert moved["due"].startswith("2027-01-05T10:00") and "DTSTART;TZID" not in text
    assert "X-APPLE-PROXIMITY:ARRIVE" in text and text.count("BEGIN:VALARM") == 2 and "X-WR-ALARMUID" not in text


def test_done_reopen_undo(tasks):
    t = tasks.add([{"title": "x"}])[0]
    tasks.complete(t["id"])
    assert tasks.all() == [] and tasks.all(include_done=True)[0]["completed"]
    tasks.undo()
    assert not tasks.all()[0]["done"]


def test_repeating_is_left_to_apple(tasks):
    lst = tasks.lists()[0]
    tasks.http.put(f"{lst['path']}rep.ics", headers={"Content-Type": "text/calendar"}, content="BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VTODO\r\nUID:REP\r\nDTSTAMP:20261230T000000Z\r\nSUMMARY:Trash\r\nDTSTART;VALUE=DATE:20270104\r\nDUE;VALUE=DATE:20270104\r\nRRULE:FREQ=WEEKLY\r\nEND:VTODO\r\nEND:VCALENDAR\r\n").raise_for_status()
    with pytest.raises(UserError):
        tasks.complete("REP")
    assert tasks.all()[0]["repeats"]


def test_undo_refuses_after_a_change_on_the_phone(tasks):
    t = tasks.add([{"title": "x"}])[0]
    tasks.update(t["id"], title="y")
    lst, href, etag, text, cal, todo = tasks._find(t["id"])
    tasks.http.put(href, content=text.replace("SUMMARY:y", "SUMMARY:phone"), headers={"Content-Type": "text/calendar"}).raise_for_status()
    with pytest.raises(UserError, match="changed since"):
        tasks.undo()
    assert tasks.all()[0]["title"] == "phone"


def test_never_overwrites_a_newer_version(tasks):
    t = tasks.add([{"title": "x"}])[0]
    _, href, etag, text, cal, _ = tasks._find(t["id"])
    tasks.http.put(href, content=text.replace("SUMMARY:x", "SUMMARY:phone"), headers={"Content-Type": "text/calendar"}).raise_for_status()
    with pytest.raises(UserError, match="just changed"):
        tasks._put(href, cal, etag)
    assert tasks.all()[0]["title"] == "phone"


def test_move_delete_and_undo(tasks):
    if len(tasks.lists()) == 1:
        tasks.create_list("Running & more")
    t = tasks.add([{"title": "Easy 5 mi"}])[0]
    assert tasks.update(t["id"], list="running & more")["list"] == "Running & more"
    assert len(tasks.all()) == 1
    tasks.undo()
    assert [x["list"] for x in tasks.all()] == [t["list"]]
    tasks.delete(t["id"])
    tasks.undo()
    assert tasks.all()[0]["title"] == "Easy 5 mi"


def test_tags():
    assert tags_in("Pack #Japan #trip-2027, see https://x.com/#frag and issue #12") == ["japan", "trip-2027"]


# --- notes ---

def test_edit_starts_from_the_newest_version(notes):
    laptop("Edit.md", "one\ntwo\n")
    notes.read("Edit.md")
    laptop("Edit.md", "one\ntwo\nthree from laptop\n")
    notes.edit("Edit.md", "one", "ONE")
    assert sh("git", "show", "main:Edit.md", cwd=ROOT / "remote.git") == "ONE\ntwo\nthree from laptop\n"


def test_saving_merges_with_a_newer_version(notes):
    laptop("Conflict.md", "old\n")
    notes.fresh = 0
    opened = notes.read("Conflict.md")
    laptop("Conflict.md", "new from laptop\n")
    both = notes.replace("Conflict.md", "stale\n", opened["version"])
    assert both["both"] and sorted(both["text"].split("\n")) == ["", "new from laptop", "stale"]  # neither is lost
    with pytest.raises(UserError, match="changed somewhere else"):
        notes.replace("Conflict.md", "x\n", "0" * 40)
    notes.create("Merge.md", "one\n\ntwo\n\nthree\n")
    opened = notes.read("Merge.md")
    laptop("Merge.md", "ONE\n\ntwo\n\nthree\n")
    merged = notes.replace("Merge.md", "one\n\ntwo\n\nTHREE\n", opened["version"])
    assert merged["text"] == "ONE\n\ntwo\n\nTHREE\n" and not merged["both"]
    assert "new from laptop" in sh("git", "show", "main:Conflict.md", cwd=ROOT / "remote.git")


def test_push_race_is_retried(notes, monkeypatch):
    laptop("Race.md", "a\n")
    real, once = notes._sync, []

    def sync(force=False):
        real(force)
        if force and not once:
            once.append(1)
            laptop("Other.md", "pushed in between\n")
    monkeypatch.setattr(notes, "_sync", sync)
    notes.append("Race.md", "b")
    files = sh("git", "ls-tree", "-r", "--name-only", "main", cwd=ROOT / "remote.git")
    assert "Other.md" in files and sh("git", "show", "main:Race.md", cwd=ROOT / "remote.git") == "a\nb\n"


def test_failed_push_says_so_and_leaves_nothing_behind(notes):
    laptop("Fail.md", "safe\n")
    hook = ROOT / "remote.git/hooks/pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    try:
        with pytest.raises(UserError, match="Couldn't save"):
            notes.append("Fail.md", "lost?")
    finally:
        hook.unlink()
    assert notes.read("Fail.md")["text"] == "safe\n"


def test_create_rename_delete_restore(notes):
    notes.create("ideas/New idea", "hello #idea")
    with pytest.raises(UserError, match="already exists"):
        notes.create("ideas/New idea.md", "x")
    notes.rename("ideas/New idea.md", "ideas/Better.md")
    notes.delete("ideas/Better.md")
    before = notes.history("ideas/Better.md")[1]["commit"]
    notes.restore("ideas/Better.md", before)
    assert notes.read("Better")["text"] == "hello #idea\n"


@pytest.mark.parametrize("path", ["../secret.md", "/etc/passwd", ".git/config", "a/../../x.md", ".obsidian/x.md"])
def test_paths_stay_inside(notes, path):
    notes.read("Life.md")
    with pytest.raises(UserError):
        notes.read(path)
    with pytest.raises(UserError):
        notes.create(path, "x")


def test_search_and_history(notes):
    assert notes.search("ramen")[0]["path"] == "travel/Tokyo.md"
    assert notes.history("travel/Tokyo.md")[0]["message"] == "From the laptop"


# --- events and views ---

def write_calendar():
    d = lambda n: day(n).replace("-", "")
    (ROOT / "ics/a.ics").write_text("\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:x",
        "BEGIN:VEVENT", "UID:1", f"DTSTART;TZID=America/New_York:{d(1)}T193000", f"DTEND;TZID=America/New_York:{d(1)}T223000", "SUMMARY:Hockey", "END:VEVENT",
        "BEGIN:VEVENT", "UID:2", f"DTSTART;VALUE=DATE:{d(-2)}", f"DTEND;VALUE=DATE:{d(3)}", "SUMMARY:Friends visit", "END:VEVENT",
        "BEGIN:VEVENT", "UID:3", f"DTSTART:{d(-7)}T150000Z", f"DTEND:{d(-7)}T160000Z", "RRULE:FREQ=WEEKLY", "SUMMARY:Class", "END:VEVENT",
        "BEGIN:VEVENT", "UID:4", f"DTSTART:{d(1)}T150000Z", f"DTEND:{d(1)}T160000Z", "STATUS:CANCELLED", "SUMMARY:Gone", "END:VEVENT",
        "END:VCALENDAR", ""]))
    (ROOT / "calendars.txt").write_text(f"My calendar http://localhost:{ICS}/a.ics\nCopy http://localhost:{ICS}/a.ics\nBroken http://localhost:{ICS}/none.ics\n")


def test_agenda_brings_it_together(tasks, notes):
    write_calendar()
    tasks.add([{"title": "Late", "due": day(-1)}, {"title": "Pack #japan", "due": day(1)}, {"title": "Someday"}])
    views = Views(tasks, notes, Events())
    a = views.agenda(days=7)
    tomorrow = a["days"][1]
    assert [e["title"] for e in tomorrow["events"]] == ["Friends visit", "Hockey"]
    assert [t["title"] for t in tomorrow["tasks"]] == ["Pack #japan"]
    assert [t["title"] for t in a["overdue"]] == ["Late"] and [t["title"] for t in a["undated"]] == ["Someday"]
    assert "Friends visit" in [e["title"] for e in a["days"][2]["events"]] and "Friends visit" not in [e["title"] for e in a["days"][3]["events"]]
    assert sum(e["title"] == "Class" for d in a["days"] for e in d["events"]) == 1
    assert a["unreadable_calendars"] == ["Broken"]


def test_saved_view_spans_reminders_and_notes(tasks, notes):
    write_calendar()
    tasks.add([{"title": "Pack #japan", "due": day(1)}, {"title": "Other"}])
    views = Views(tasks, notes, Events())
    views.save("Japan", tags=["#Japan"])
    views.save("japan", tags=["japan"])
    assert len(views.saved()) == 1
    r = views.open("Japan")
    assert [t["title"] for t in r["tasks"]] == ["Pack #japan"] and [n["path"] for n in r["notes"]] == ["travel/Tokyo.md"]
    assert views.find(when="week")["tasks"] and not views.find(when="undated", text="pack")["tasks"]
    views.remove("Japan")


# --- backup ---

def test_backup_and_restore(tasks):
    tasks.add([{"title": "Keep me", "due": "2027-01-04T09:00", "notes": "é, line\ntwo"}])
    before = raw(tasks, tasks.all()[0]["id"])
    assert backup.run(tasks) == 1
    assert backup.run(tasks) == 1
    assert sh("git", "rev-list", "--count", config.BACKUP_BRANCH, cwd=ROOT / "remote.git").strip() == "1"
    tasks.http.delete(tasks.lists()[0]["path"])  # lose the whole list
    assert backup.restore(tasks) == 1
    assert raw(tasks, tasks.all()[0]["id"]) == before
    assert backup.restore(tasks) == 0
    assert "reminders" not in sh("git", "ls-tree", "--name-only", "main", cwd=ROOT / "remote.git")
