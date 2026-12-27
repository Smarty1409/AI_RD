"""Owner-private permission and task state for one local executor."""

import fcntl
import os
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


class Stop(Exception):
    def __init__(self, state: str, detail: str):
        super().__init__(detail)
        self.state, self.detail = state, detail


def private_directory(path: Path) -> None:
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700 or path.resolve() != path):
        raise Stop("denied", "Executor directory must be private, owned and free of links")


class Journal:
    """The active row is a crash marker, never a queue of work to replay."""

    def __init__(self, directory: Path):
        self.directory = directory
        private_directory(directory)
        path = directory / "executor.sqlite3"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600):
                raise Stop("denied", "Unsafe executor database")
        finally:
            os.close(fd)
        self.db = sqlite3.connect(path, timeout=0.1)
        self.db.executescript("""
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS permission (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                workspace TEXT NOT NULL, generation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS active (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                task TEXT NOT NULL, canceled INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS samples (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                workspace TEXT NOT NULL, generation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS microphone (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                workspace TEXT NOT NULL, generation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS youtube (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                workspace TEXT NOT NULL, channel TEXT NOT NULL, generation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memory_access (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                scope TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('read','write')),
                generation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS memories (
                revision INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, value TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('confirmed','uncertain','observed')),
                updated INTEGER NOT NULL, expires INTEGER, uses INTEGER NOT NULL CHECK(uses>=0),
                UNIQUE(scope,kind,name)
            );
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP,
                task TEXT, state TEXT NOT NULL, detail TEXT NOT NULL
            );
        """)

    def log(self, task, state, detail):
        self.db.execute("INSERT INTO events(task,state,detail) VALUES(?,?,?)", (task, state, detail))

    def grant(self, identity: str):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO permission VALUES(1,?,?)",
                            (identity, uuid4().hex))
            self.log(None, "granted", "Allow VS Code with the registered AI_RD folder")

    def grant_samples(self, identity):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO samples VALUES(1,?,?)", (identity, uuid4().hex))
            self.log(None, "granted", "Allow inspection of the two bundled samples")

    def sample_permission(self):
        return self.db.execute("SELECT workspace,generation FROM samples").fetchone()

    def grant_microphone(self, identity):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO microphone VALUES(1,?,?)", (identity, uuid4().hex))
            self.log(None, "granted", "Allow user-started microphone windows only")

    def microphone_permission(self):
        return self.db.execute("SELECT workspace,generation FROM microphone").fetchone()

    def grant_youtube(self, identity, channel):
        from .planning import channel_handle
        handle = channel_handle(channel)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO youtube VALUES(1,?,?,?)",
                            (identity, handle, uuid4().hex))
            self.log(None, "granted", "Allow reviewed YouTube playback for " + handle)

    def youtube_permission(self):
        return self.db.execute("SELECT workspace,channel,generation FROM youtube").fetchone()

    def revoke_youtube(self):
        with self.db:
            self.db.execute("DELETE FROM youtube")
            self.log(None, "revoked", "YouTube playback disabled")

    def revoke_microphone(self):
        with self.db:
            self.db.execute("DELETE FROM microphone")
            self.log(None, "revoked", "Microphone disabled")

    def revoke(self, *, samples_only=False):
        with self.db:
            self.db.execute("DELETE FROM samples")
            if not samples_only:
                self.db.execute("DELETE FROM permission")
                self.db.execute("DELETE FROM memory_access")
                self.db.execute("DELETE FROM microphone")
                self.db.execute("DELETE FROM youtube")
            self.log(None, "revoked", "Removed sample permission" if samples_only
                     else "Removed local permissions")

    def permission(self):
        return self.db.execute("SELECT workspace,generation FROM permission").fetchone()

    @contextmanager
    def exclusive(self):
        """A kernel lock distinguishes a live executor from a crashed process."""
        fd = os.open(self.directory / "run.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                stale = self.db.execute("SELECT task FROM active").fetchone()
                if stale:
                    self.finish(stale[0], "unknown", "Interrupted. Check any dispatched steps before retrying")
            yield True
        finally:
            os.close(fd)

    def last_state(self, task):
        row = self.db.execute("SELECT state FROM events WHERE task=? ORDER BY seq DESC LIMIT 1",
                              (task,)).fetchone()
        return row[0] if row else None

    def start(self, task, *, confirmed=False):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if confirmed and self.last_state(task) != "planned":
                raise Stop("denied", "This plan is no longer pending")
            self.db.execute("INSERT INTO active(singleton,task) VALUES(1,?)", (task,))
            self.log(task, "checking", "Validating local request and permission")

    def check_cancel(self, task):
        row = self.db.execute("SELECT canceled FROM active WHERE task=?", (task,)).fetchone()
        if row != (0,):
            raise Stop("canceled", "Cancellation requested")

    def cancel(self, task):
        with self.db:
            result = self.db.execute("UPDATE active SET canceled=1 WHERE task=?", (task,))
            if not result.rowcount:
                if self.last_state(task) == "planned":
                    self.log(task, "canceled", "Pending plan canceled")
                    return
                self.log(None, "denied", "No matching active task to cancel")
            else:
                self.log(task, "cancel_requested", "Local operator requested cancellation")
        if not result.rowcount:
            raise Stop("denied", "No matching active task")

    def finish(self, task, state, detail):
        self.log(task, state, detail)
        self.db.execute("DELETE FROM active WHERE task=?", (task,))

    def recent(self):
        with self.exclusive():
            return self.db.execute(
                "SELECT at,task,state,detail FROM events ORDER BY seq DESC LIMIT 25"
            ).fetchall()[::-1]
