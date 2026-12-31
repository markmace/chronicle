"""Copies of every reminder, on their own branch of the notes repository, so losing the server loses nothing.

Each copy is a commit, so this is also a history that includes changes made on the phone.
  python -m chronicle.backup            back up now
  python -m chronicle.backup restore    put back reminders that are missing from the server
"""
import json
import shutil
import sys
import threading
import time
import traceback

from . import config
from .config import JsonFile, UserError
from .notes import git
from .tasks import Tasks

DIR = config.DATA / "backup"
STATUS = JsonFile(config.DATA / "backup-status.json", {})
LOCK = threading.Lock()


def _checkout():
    if not (DIR / ".git").exists():
        DIR.mkdir(parents=True, exist_ok=True)
        git(DIR, "init", "-q")
        git(DIR, "remote", "add", "origin", config.NOTES_REMOTE)
    branch = config.BACKUP_BRANCH
    if git(DIR, "ls-remote", "origin", f"refs/heads/{branch}").strip():
        git(DIR, "fetch", "-q", "origin", branch)
        git(DIR, "checkout", "-q", "-f", "-B", branch, "FETCH_HEAD")
    else:
        git(DIR, "checkout", "-q", "--orphan", branch, check=False)
    return branch


def run(tasks=None):
    tasks = tasks or Tasks()
    with LOCK:
        lists = tasks.lists()
        raw = list(tasks.raw())  # read it all first: a failure here must leave the old backup alone
        branch = _checkout()
        root = DIR / "reminders"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir()
        (root / "lists.json").write_text(json.dumps({x["path"].strip("/").rsplit("/", 1)[-1]: x["name"] for x in lists}, indent=1, sort_keys=True))
        for lst, href, _, text in raw:
            folder, file = href.strip("/").split("/")[-2:]
            (root / folder).mkdir(exist_ok=True)
            (root / folder / file).write_text(text, newline="")
        git(DIR, "add", "-A")
        if git(DIR, "diff", "--cached", "--quiet", check=False).returncode:
            git(DIR, "commit", "-q", "-m", f"Reminders backup: {len(raw)} items")
        git(DIR, "push", "-q", "origin", f"HEAD:{branch}")
        STATUS.save({"at": config.now().isoformat(timespec="seconds"), "items": len(raw)})
        return len(raw)


def restore(tasks=None):
    tasks = tasks or Tasks()
    with LOCK:
        _checkout()
        root = DIR / "reminders"
        names = json.loads((root / "lists.json").read_text())
        have = {x["path"].strip("/").rsplit("/", 1)[-1] for x in tasks.lists()}
        there = {href.strip("/").rsplit("/", 1)[-1] for _, href, _, _ in tasks.raw()}
        count = 0
        for folder, name in names.items():
            if folder not in have:
                tasks.make_collection(f"/{config.CAL_USER}/{folder}/", name)
            for f in sorted((root / folder).glob("*.ics")):
                if f.name not in there:
                    tasks._call("PUT", f"/{config.CAL_USER}/{folder}/{f.name}", f.read_bytes(), If_None_Match="*")
                    count += 1
        return count


def loop(tasks, every=1800):
    while True:
        try:
            run(tasks)
        except Exception as e:
            if not isinstance(e, (UserError, RuntimeError)):
                traceback.print_exc()
            else:
                print("Backup failed:", e, flush=True)
        time.sleep(every)


if __name__ == "__main__":
    if sys.argv[1:] == ["restore"]:
        print(f"Put back {restore()} reminders")
    else:
        print(f"Backed up {run()} reminders")
