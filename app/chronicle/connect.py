"""python -m chronicle.connect NAME=CALENDAR_ID ...: check that each calendar can be read and changed, then print the new calendars.txt."""
import sys

from . import config
from .config import UserError
from .google import Google


def main(pairs):
    google, new = Google(), {}
    for pair in pairs:
        name, _, calendar = pair.partition("=")
        if not name.strip() or not calendar.strip():
            raise UserError(f'{pair!r} should look like "General=me@gmail.com"')
        r = google._call("GET", calendar, params={"maxResults": 1})
        if r.get("accessRole") not in ("writer", "owner"):
            raise UserError(f'{calendar} is shared, but only for reading. Change it to "Make changes to events".')
        print(f"{calendar}: connected, events can be changed", file=sys.stderr)
        new[name.strip()] = calendar.strip()
    try:
        old = config.CALENDARS_FILE.read_text().splitlines()
    except FileNotFoundError:
        old = []
    ids = {f"google:{c}" for c in new.values()}
    keep = [x for x in old if x.strip() and (x.startswith("#") or (x.strip().rsplit(None, 1)[0] not in new and x.split()[-1] not in ids))]
    print("\n".join(keep + [f"{n}  google:{c}" for n, c in new.items()]))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except UserError as e:
        sys.exit(str(e))
