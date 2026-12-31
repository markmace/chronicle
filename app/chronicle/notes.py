"""Notes: the Markdown files of a GitHub repository, edited in small commits.

Each change starts from the newest version on GitHub and is pushed before we say it worked, so this
server never holds the only copy, and an old copy can never replace a newer one.
"""
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath

from . import config
from .config import UserError
from .tasks import tags_in

GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "Chronicle", "GIT_AUTHOR_EMAIL": "chronicle@localhost",
           "GIT_COMMITTER_NAME": "Chronicle", "GIT_COMMITTER_EMAIL": "chronicle@localhost"}


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, capture_output=True, text=True, timeout=60,
                       env={**os.environ, **GIT_ENV})
    if check and r.returncode:
        raise RuntimeError(r.stderr.strip() or r.stdout.strip())
    return r.stdout if check else r


class Notes:
    REFRESH = 20  # seconds a read may be behind GitHub

    def __init__(self):
        self.dir = config.DATA / "notes"
        self.lock = threading.RLock()
        self.fresh = 0.0

    def connected(self):
        try:
            with self.lock:
                self._sync()
            return True
        except UserError:
            return False

    def _sync(self, force=False):
        if not config.NOTES_REMOTE:
            raise UserError("Notes aren't connected yet.")
        if not force and time.monotonic() - self.fresh < self.REFRESH and self.fresh:
            return
        try:
            if not (self.dir / ".git").exists():
                self.dir.mkdir(parents=True, exist_ok=True)
                git(self.dir, "init", "-q")
                git(self.dir, "remote", "add", "origin", config.NOTES_REMOTE)
            git(self.dir, "fetch", "-q", "origin", config.NOTES_BRANCH)
            git(self.dir, "checkout", "-q", "-f", "-B", config.NOTES_BRANCH, "FETCH_HEAD")
            git(self.dir, "clean", "-fdq")
        except (RuntimeError, subprocess.TimeoutExpired):
            raise UserError("Can't reach the notes on GitHub. Check the deploy key, or try again shortly.")
        self.fresh = time.monotonic()

    def _path(self, path):
        p = PurePosixPath(path.strip())
        if p.suffix != ".md":
            p = PurePosixPath(f"{p}.md")
        full = self.dir / p
        hidden = any(part.startswith(".") for part in p.parts)
        if p.is_absolute() or hidden or not full.resolve().is_relative_to(self.dir.resolve()):
            raise UserError(f"{path!r} is not a path to a note.")
        return str(p), full

    def _files(self):
        return sorted((p for p in self.dir.rglob("*.md")
                       if p.is_file() and not p.is_symlink()
                       and not any(x.startswith(".") for x in p.relative_to(self.dir).parts)),
                      key=lambda p: str(p).lower())

    def list(self, folder=""):
        with self.lock:
            self._sync()
            names = [p.relative_to(self.dir).as_posix() for p in self._files()]
        prefix = folder.strip("/") + "/" if folder.strip("/") else ""
        return [n for n in names if n.startswith(prefix)]

    def read(self, path):
        with self.lock:
            self._sync()
            name, full = self._path(path)
            if not full.is_file():
                # Obsidian links give the bare name of a note in any folder
                same = [p for p in self._files() if p.name.lower() == full.name.lower()] if "/" not in name else []
                if len(same) != 1:
                    raise UserError(f"There is no note called {name!r}.")
                full, name = same[0], same[0].relative_to(self.dir).as_posix()
            return {"path": name, "text": full.read_text(errors="replace"), "version": self._version(full)}

    def _version(self, full):
        return git(self.dir, "hash-object", "--no-filters", str(full)).strip()

    def search(self, query, limit=20):
        words = query.lower().split()
        if not words:
            raise UserError("What should I search for?")
        with self.lock:
            self._sync()
            texts = [(p.relative_to(self.dir).as_posix(), p.read_text(errors="replace")) for p in self._files()]
        hits = []
        for name, text in texts:
            low = (name + "\n" + text).lower()
            if all(w in low for w in words):
                lines = [x.strip()[:200] for x in text.splitlines() if any(w in x.lower() for w in words)]
                hits.append({"path": name, "lines": lines[:3], "tags": tags_in(text)})
        hits.sort(key=lambda h: not all(w in h["path"].lower() for w in words))
        return hits[:limit]

    def tagged(self):
        with self.lock:
            self._sync()
            return [{"path": p.relative_to(self.dir).as_posix(), "tags": tags_in(p.read_text(errors="replace"))} for p in self._files()]

    # --- changing ---

    def _change(self, message, work):
        """Run work() on the newest files, commit and push. If someone pushed meanwhile, start again."""
        with self.lock:
            for _ in range(4):
                self._sync(force=True)
                try:
                    result = work()
                    git(self.dir, "add", "-A")
                    if git(self.dir, "diff", "--cached", "--quiet", check=False).returncode == 0:
                        return result
                    git(self.dir, "commit", "-q", "-m", message)
                    if git(self.dir, "push", "-q", "origin", f"HEAD:{config.NOTES_BRANCH}", check=False).returncode == 0:
                        return result
                except BaseException:
                    self.fresh = 0
                    raise
                self.fresh = 0
            raise UserError("Couldn't save to GitHub, so nothing was changed. The deploy key may lack write access.")

    def create(self, path, text):
        name, full = self._path(path)

        def work():
            if full.exists():
                raise UserError(f"{name!r} already exists. Edit it instead.")
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(text if text.endswith("\n") else text + "\n")
            return self.read_now(name, full)
        return self._change(f"Add {name}", work)

    def read_now(self, name, full):
        return {"path": name, "text": full.read_text(newline=""), "version": self._version(full)}

    def _existing(self, path):
        name, full = self._path(path)
        if not full.is_file():
            raise UserError(f"There is no note called {name!r}.")
        return name, full

    def edit(self, path, old, new):
        def work():
            name, full = self._existing(path)
            text = full.read_text(newline="")
            count = text.count(old) if old else 0
            if count != 1:
                raise UserError("That text isn't in the note. Read it again first." if not count else
                                f"That text is in the note {count} times. Include more of what surrounds it.")
            full.write_text(text.replace(old, new))
            return self.read_now(name, full)
        return self._change(f"Edit {self._path(path)[0]}", work)

    def append(self, path, text):
        def work():
            name, full = self._existing(path)
            now = full.read_text(newline="")
            full.write_text(now + ("" if now.endswith("\n") or not now else "\n") + text.rstrip("\n") + "\n")
            return self.read_now(name, full)
        return self._change(f"Add to {self._path(path)[0]}", work)

    def replace(self, path, text, version):
        """Save a whole note that was read at version. What someone else changed since is merged in.
        Where both changed the same lines, both stay, and "both" is set so that the writer can be told."""
        def work():
            name, full = self._existing(path)
            mine, both = text if text.endswith("\n") or not text else text + "\n", False
            if self._version(full) != version:
                base = git(self.dir, "cat-file", "blob", version, check=False) if re.fullmatch(r"[0-9a-f]{40,64}", version) else None
                if base is None or base.returncode:
                    raise UserError("This note was changed somewhere else since you opened it. Copy your text, reload, and merge it.")
                with tempfile.TemporaryDirectory() as tmp:
                    files = [Path(tmp, x) for x in ("mine", "base", "theirs")]
                    for f, content in zip(files, (mine, base.stdout, full.read_text())):
                        f.write_text(content)
                    merged = git(self.dir, "merge-file", "-p", *map(str, files), check=False)
                    both = merged.returncode != 0
                    mine = git(self.dir, "merge-file", "-p", "--union", *map(str, files)) if both else merged.stdout
            full.write_text(mine)
            return {**self.read_now(name, full), "both": both}
        return self._change(f"Edit {self._path(path)[0]}", work)

    def delete(self, path):
        def work():
            name, full = self._existing(path)
            full.unlink()
            return name
        return self._change(f"Delete {self._path(path)[0]}", work)

    def rename(self, path, new_path):
        def work():
            name, full = self._existing(path)
            new, target = self._path(new_path)
            if target.exists():
                raise UserError(f"{new!r} already exists.")
            target.parent.mkdir(parents=True, exist_ok=True)
            full.rename(target)
            return new
        return self._change(f"Rename {self._path(path)[0]} to {self._path(new_path)[0]}", work)

    def history(self, path, limit=15):
        with self.lock:
            self._sync()
            name, _ = self._path(path)
            out = git(self.dir, "log", f"-{limit}", "--format=%h%x09%cI%x09%s", "--", name)
        return [dict(zip(("commit", "at", "message"), line.split("\t", 2))) for line in out.splitlines()]

    def restore(self, path, commit):
        """Bring back a note as it was after a commit, also a deleted one."""
        if not re.fullmatch(r"[0-9a-f]{4,40}", commit):
            raise UserError("Give a commit from the note's history.")

        def work():
            name, full = self._path(path)
            old = git(self.dir, "show", f"{commit}:{name}", check=False)
            if old.returncode:
                raise UserError(f"{name!r} doesn't exist in {commit}.")
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(old.stdout)
            return self.read_now(name, full)
        return self._change(f"Restore {self._path(path)[0]} from {commit}", work)
