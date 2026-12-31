"""Settings from the environment, plus the few things that change while running."""
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
CAL_URL = os.environ.get("CAL_URL", "http://radicale:5232").rstrip("/")
CAL_USER = os.environ.get("CAL_USER", "me")
CAL_PASSWORD = os.environ.get("CAL_PASSWORD", "")
DATA = Path(os.environ.get("DATA_DIR", "/data"))
NOTES_REMOTE = os.environ.get("NOTES_REMOTE", "")
NOTES_BRANCH = os.environ.get("NOTES_BRANCH", "main")
BACKUP_BRANCH = os.environ.get("BACKUP_BRANCH", "chronicle-backup")
CALENDARS_FILE = Path(os.environ.get("CALENDARS_FILE", "/config/calendars.txt"))
GOOGLE_KEY = Path(os.environ.get("GOOGLE_KEY", "/keys/google.json"))
GOOGLE_API = os.environ.get("GOOGLE_API", "https://www.googleapis.com/calendar/v3")
HOME_TZ = os.environ.get("HOME_TZ", "America/New_York")


class UserError(Exception):
    """A problem worth showing to the person or their assistant as it is."""


class JsonFile:
    """A small JSON file, replaced whole on each save so a crash can't leave half of one."""

    def __init__(self, path, default):
        self.path, self.default, self.lock = Path(path), default, threading.RLock()

    def load(self):
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return json.loads(json.dumps(self.default))

    def save(self, value):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(value, f, indent=1)
        tmp.replace(self.path)


settings = JsonFile(DATA / "settings.json", {})


def timezone_name():
    return settings.load().get("tz", HOME_TZ)


def set_timezone(name):
    try:
        ZoneInfo(name)
    except Exception:
        raise UserError(f"{name!r} is not a time zone name. Use one like America/New_York or Asia/Tokyo.")
    with settings.lock:
        settings.save({**settings.load(), "tz": name})


def tz():
    return ZoneInfo(timezone_name())


def now():
    return datetime.now(tz())
