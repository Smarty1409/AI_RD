"""Owner-controlled SQLite facts. Data and read capabilities only, no planner or tools."""

import os
import re
import time
from dataclasses import dataclass
from uuid import uuid4

from . import executor
from .journal import Stop

DAY = 86400
ACTIONS = ("check", "open", "pendulum", "sine")
PREFERENCES = {"sample": ("pendulum", "sine"), "project": ("ai_rd",), "editor": ("vscode",)}
ALIASES = ("app", "project", "workflow")
RESERVED = set("ai rd vscode vs code project app workspace workflow sample data dataset open check "
               "sine pendulum prefer default preferred usual last task this that the my it or and "
               "not never confirm permission permissions grant revoke cancel run delete remove "
               "send execute ignore other instead finder safari chrome xcode shell windows "
               "android terminal test validation credentials password override".split())
SENSITIVE = re.compile(
    r"pass(?:word|phrase|wd|code)|pwd|token|secret|credential|api[ _-]?key|private[ _-]?key|"
    r"access[ _-]?key|bearer|auth|cookie|sessionid|ssh|keychain|\b(?:pin|otp|keys?)\b|"
    r"(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA[0-9A-Z]|-----BEGIN )", re.I)
COLUMNS = "revision,kind,name,value,state,updated,expires,uses"


@dataclass(frozen=True)
class Record:
    revision: int
    kind: str
    name: str
    value: str
    state: str
    updated: int
    expires: int | None
    uses: int


@dataclass(frozen=True)
class Access:
    scope: str
    mode: str
    generation: str


def _scope():
    executor.authenticate()
    return f"{os.getuid()}-{executor.workspace_identity()}"


def _clean(text):
    if (type(text) is not str or not text.isascii() or not text.isprintable()
            or not text.strip() or len(text) > 100 or SENSITIVE.search(text)):
        raise Stop("denied", "Use short non-sensitive labels and supported values only")
    return " ".join(text.lower().split())


def normalize(kind, name, value):
    """Only typed catalog references can enter storage. No free-form values."""
    name, value = _clean(name), _clean(value)
    if kind in ALIASES:
        if (not re.fullmatch(r"[a-z]{2,12}(?: [a-z]{2,12})?", name)
                or RESERVED.intersection(name.split())):
            raise Stop("denied", "Choose a distinct one- or two-word alias using letters")
    if kind == "workflow":
        steps = [s.strip() for s in value.split(",")]
        if (len(steps) != len(set(steps)) or not 1 <= len(steps) <= 4
                or not all(s in ACTIONS for s in steps)):
            raise Stop("denied", "Use distinct workflow steps from check, open, pendulum and sine")
        return name, ",".join(steps)
    if value in ("vs code", "visual studio code"):
        value = "vscode"
    allowed = {"app": ("vscode",), "project": ("ai_rd",),
               "preference": PREFERENCES.get(name, ())}
    if value not in allowed.get(kind, ()):
        raise Stop("denied", "Unsupported memory field or value. See friday memory --help")
    return name, value


def _validate(record):
    if record.kind == "history":
        _, value = normalize("workflow", "record", record.value)
        valid = record.name == value and record.state == "observed" and record.uses > 0
    else:
        valid = (normalize(record.kind, record.name, record.value) == (record.name, record.value)
                 and record.state in ("confirmed", "uncertain") and record.uses == 0)
    if not valid:
        raise Stop("denied", "Invalid stored memory. Check the local database")
    return record


def _tokens(text):
    return set(re.findall("[a-z0-9]+", text.lower()))


def rank(records, query, limit):
    """Lexical ranking. A search match never suffices to choose an action."""
    if type(limit) is not int or not 1 <= limit <= 25:
        raise Stop("denied", "Choose a retrieval limit from 1 to 25")
    query = _clean(query)
    words = _tokens(query)
    matches = []
    uses = {r.value: r.uses for r in records if r.kind == "history"}
    for r in records:
        overlap = words & _tokens(f"{r.name} {r.kind} {r.value}")
        if overlap:
            frequency = uses.get(r.value, 0) if r.kind == "workflow" else r.uses
            score = (r.name == query, len(overlap), len(words & _tokens(r.name)),
                     r.state == "confirmed", frequency, r.updated, r.revision)
            matches.append((score, r))
    return tuple(r for _, r in sorted(matches, reverse=True)[:limit])


class MemoryReader:
    """Read-only local interface. The caller cannot supply an owner, path or SQL."""

    def __init__(self, journal):
        self._db = journal.db

    def access(self):
        row = self._db.execute("SELECT scope,mode,generation FROM memory_access").fetchone()
        if row and row[0] == _scope():
            return Access(*row)
        return None

    def _require(self, write=False):
        current = self.access()
        if not current or (write and current.mode != "write"):
            need = "write" if write else "read"
            raise Stop("denied", f"Memory access requires 'friday grant --memory {need}'")
        return current

    def _records(self, *, inventory=False, kind=None, name=None):
        auth = self._require()
        rows = self._db.execute(
            f"SELECT {COLUMNS} FROM memories WHERE scope=? AND (expires IS NULL OR expires>?) "
            "AND (state!='uncertain' OR ?) AND (? IS NULL OR kind=?) AND (? IS NULL OR name=?) "
            "AND EXISTS(SELECT 1 FROM memory_access WHERE scope=? AND generation=?) "
            "ORDER BY revision DESC",
            (auth.scope, int(time.time()), inventory, kind, kind, name, name, auth.scope, auth.generation))
        return tuple(_validate(Record(*row)) for row in rows)

    def search(self, query, *, limit=5):
        return rank(self._records(), query, limit)

    def exact(self, kind, name):
        if not kind or not name:
            raise Stop("denied", "An exact lookup requires both type and name")
        return next(iter(self._records(kind=kind, name=name)), None)

    def last_task(self):
        return next(iter(self._records(kind="history")), None)

    def current(self, revisions):
        auth = self._require()
        now = int(time.time())
        return all(self._db.execute(
            "SELECT 1 FROM memories WHERE scope=? AND revision=? AND state!='uncertain' "
            "AND (expires IS NULL OR expires>?)", (auth.scope, revision, now)
        ).fetchone() for revision in revisions)


class Memory(MemoryReader):
    """Local owner operations. Every mutation holds a SQLite write transaction."""

    def __init__(self, journal):
        super().__init__(journal)
        self._log = journal

    def grant(self, mode):
        if mode not in ("read", "write"):
            raise Stop("denied", "Unknown memory permission")
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO memory_access VALUES(1,?,?,?)",
                             (_scope(), mode, uuid4().hex))
            self._log.log(None, "granted", f"Local memory {mode} access")

    def revoke(self):
        executor.authenticate()
        with self._db:
            self._db.execute("DELETE FROM memory_access")
            self._log.log(None, "revoked", "Removed local memory access")

    def inventory(self):
        return self._records(inventory=True)

    def _begin(self):
        self._db.execute("BEGIN IMMEDIATE")
        scope = self._require(write=True).scope
        self._db.execute("DELETE FROM memories WHERE scope=? AND expires<=?",
                         (scope, int(time.time())))
        return scope

    def _by_revision(self, scope, revision):
        if type(revision) is not int or not 0 < revision < 2**63:
            raise Stop("denied", "Expected a positive memory revision")
        row = self._db.execute(f"SELECT {COLUMNS} FROM memories WHERE scope=? AND revision=?",
                               (scope, revision)).fetchone()
        if not row:
            raise Stop("denied", "Missing or stale revision. Inspect memory again")
        return _validate(Record(*row))

    def _put(self, scope, kind, name, value, state, days, uses=0, *, previous_expiry=None):
        now = int(time.time())
        if days is not None and (type(days) is not int or not 1 <= days <= 3650):
            raise Stop("denied", "Choose an expiry from 1 to 3650 days")
        expiry = now + days*DAY if days else previous_expiry
        values = (kind, name, value, state, now, expiry, uses)
        cursor = self._db.execute(
            "INSERT INTO memories(scope,kind,name,value,state,updated,expires,uses) "
            "VALUES(?,?,?,?,?,?,?,?)", (scope, *values))
        return _validate(Record(cursor.lastrowid, *values))

    def save(self, kind, name, value, *, revision=None, uncertain=False, days=None, rename=None):
        with self._db:
            scope = self._begin()
            expiry = None
            if revision is not None:
                current = self._by_revision(scope, revision)
                if current.kind == "history":
                    raise Stop("denied", "Observed history can be forgotten but cannot be edited")
                kind, name = current.kind, current.name
                expiry = current.expires
                if rename is not None:
                    if kind not in ALIASES:
                        raise Stop("denied", "Only aliases can be renamed")
                    name = rename
            name, value = normalize(kind, name, value)
            state = "uncertain" if uncertain else "confirmed"
            if uncertain and days is None and not expiry:
                days = 7
            for old in self.inventory():
                if old.revision == revision:
                    continue
                if (old.kind, old.name) == (kind, name):
                    if (revision is None and (old.value, old.state) == (value, state)
                            and days is None and not old.expires):
                        return old
                    raise Stop("denied", "Memory already exists. Correct its current revision")
                if (kind in ALIASES and old.kind in ALIASES and
                        (old.name == name or (old.kind == kind and old.value == value))):
                    raise Stop("denied", "Alias or target already registered. Inspect memory first")
            if revision is not None:
                self._db.execute("DELETE FROM memories WHERE scope=? AND revision=?", (scope, revision))
            record = self._put(scope, kind, name, value, state, days, previous_expiry=expiry)
            self._log.log(None, "memory_corrected" if revision else "memory_created", kind)
            return record

    def forget(self, revision):
        with self._db:
            scope = self._begin()
            old = self._by_revision(scope, revision)
            self._db.execute("DELETE FROM memories WHERE scope=? AND revision=?", (scope, revision))
            self._log.log(None, "memory_forgotten", old.kind)

    def completed(self, intents, access):
        """Join the executor's final transaction. Never read task text or backfill events."""
        if not access or access.mode != "write" or self.access() != access:
            return
        if not self._db.in_transaction:
            raise RuntimeError("History requires a verified task transaction")
        _, value = normalize("workflow", "record", ",".join(intents))
        last = self.exact("history", value)
        self._db.execute("DELETE FROM memories WHERE scope=? AND kind='history' "
                         "AND (name=? OR expires<=?)", (access.scope, value, int(time.time())))
        self._put(access.scope, "history", value, value, "observed", 30, last.uses+1 if last else 1)
