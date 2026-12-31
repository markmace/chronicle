import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

ROOT = Path(tempfile.mkdtemp(prefix="chronicle-test-"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


CAL, WEB, ICS, GOO = free_port(), free_port(), free_port(), free_port()
os.environ.update(BASE_URL=f"http://localhost:{WEB}", APP_PASSWORD="correct-horse-battery", CAL_URL=f"http://127.0.0.1:{CAL}",
                  CAL_USER="me", CAL_PASSWORD="pw", DATA_DIR=str(ROOT / "data"), NOTES_REMOTE=str(ROOT / "remote.git"),
                  CALENDARS_FILE=str(ROOT / "calendars.txt"), GOOGLE_KEY=str(ROOT / "google.json"),
                  GOOGLE_API=f"http://127.0.0.1:{GOO}", NO_PROXY="*", no_proxy="*")


def day(n):
    from chronicle import config
    return (config.now().date() + timedelta(days=n)).isoformat()


def sh(*args, cwd=ROOT):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


def laptop(path, text, message="From the laptop"):
    """Push a change to the notes the way Obsidian on the laptop would."""
    d = Path(tempfile.mkdtemp(dir=ROOT))
    sh("git", "clone", "-q", str(ROOT / "remote.git"), str(d))
    (d / path).parent.mkdir(parents=True, exist_ok=True)
    (d / path).write_text(text)
    sh("git", "add", "-A", cwd=d)
    sh("git", "-c", "user.name=L", "-c", "user.email=l@l", "commit", "-qm", message, cwd=d)
    sh("git", "push", "-q", "origin", "HEAD:main", cwd=d)


@pytest.fixture(scope="session", autouse=True)
def services():
    sh("git", "init", "-q", "--bare", "-b", "main", str(ROOT / "remote.git"))
    laptop("Life.md", "# Life\n- [ ] Call plumber\n")
    laptop("travel/Tokyo.md", "# Tokyo\nRamen list #japan\n")
    (ROOT / "users").write_text("me:pw\n")
    radicale = subprocess.Popen([sys.executable, "-m", "radicale", "--hosts", f"127.0.0.1:{CAL}", "--auth-type", "htpasswd",
                                 "--auth-htpasswd-filename", str(ROOT / "users"), "--auth-htpasswd-encryption", "plain",
                                 "--storage-filesystem-folder", str(ROOT / "cal")], stderr=subprocess.DEVNULL)
    (ROOT / "ics").mkdir()
    handler = type("H", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *a: None,
                   "__init__": lambda self, *a, **k: http.server.SimpleHTTPRequestHandler.__init__(self, *a, directory=str(ROOT / "ics"), **k)})
    web = http.server.ThreadingHTTPServer(("127.0.0.1", ICS), handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    from fake_google import Handler
    key = rsa.generate_private_key(65537, 2048)
    Handler.public = key.public_key()
    pem = key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode()
    (ROOT / "google.json").write_text(json.dumps({"client_email": "chronicle@test", "private_key": pem, "token_uri": f"http://127.0.0.1:{GOO}/token"}))
    google = http.server.ThreadingHTTPServer(("127.0.0.1", GOO), Handler)
    threading.Thread(target=google.serve_forever, daemon=True).start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", CAL), 0.1).close()
            break
        except OSError:
            time.sleep(0.1)
    from chronicle.tasks import Tasks
    Tasks().create_list("Life")
    yield
    radicale.terminate()
