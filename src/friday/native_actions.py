"""Single-use native approval policy. No free-form tools or persisted approvals."""

import hashlib
import json
import re
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from . import executor, ipc
from .journal import Stop
from .vscode import VSCode

LIFETIME = 60
RISK = {"app.open": "local", executor.TOOL: "workspace", "web.open": "external"}
FAILURES = (Stop, sqlite3.Error, OSError, ValueError, subprocess.SubprocessError)


@dataclass(frozen=True)
class Target:
    operation: str
    name: str

    def validate(self):
        allowed = ((self.operation == "app.open" and self.name in ipc.REGISTERED_APPS)
                   or (self.operation == executor.TOOL and self.name == "AI_RD")
                   or (self.operation == "web.open" and ipc.website(self.name)))
        if not allowed:
            raise Stop("denied", "Unregistered action target")

    def audit(self):
        self.validate()
        # Paths and approval IDs do not belong in the persistent journal.
        name = self.name if self.operation != "web.open" else self.name.split("/")[2]
        return json.dumps([self.operation, name, RISK[self.operation],
                           hashlib.sha256(self.name.encode()).hexdigest()])


def explicit_target(text):
    """Only direct text can create an action. Never infer from a draft or memory."""
    if not text.isascii() or not text.isprintable():
        return None
    match = re.fullmatch(r"(?:please )?(?:open|launch) (?:the )?(calculator|textedit)(?: app)?[.!]?",
                         text, re.I)
    if match:
        return Target("app.open", next(name for name in ipc.REGISTERED_APPS if name.lower() == match[1].lower()))
    if re.fullmatch(r"(?:please )?open (?:my |the )?ai[_ ]rd(?: project| workspace)? in "
                    r"(?:vs code|vscode|visual studio code)[.!]?", text, re.I):
        return Target(executor.TOOL, "AI_RD")
    match = re.fullmatch(r"(?i:(?:please )?open (?:website )?)(https://\S+)", text)
    if match and ipc.website(match[1]):
        return Target("web.open", match[1])
    if "://" in text or re.match(r"(?i)(?:please )?open (?:website |www\.)", text):
        raise Stop("denied", "Use one explicit HTTPS website")
    return None


@dataclass(frozen=True)
class Proposal:
    task: str
    approval: str
    target: Target
    owner: str
    grant: tuple | None
    revision: int
    deadline: float
    wall_deadline: float

    def expired(self):
        return time.monotonic() >= self.deadline or time.time() >= self.wall_deadline

    def wire(self):
        return {"plan_id": self.task, "approval_id": self.approval, "approval_required": True,
                "steps": [{"operation": self.target.operation, "target": self.target.name}]}


class MacLauncher:
    """Only the signed bundle's fixed, digest-pinned Launch Services bridge."""

    def __init__(self, helper: Path, digest: str):
        self.helper = helper
        self.digest = digest

    def open(self, target, guard, dispatch):
        target.validate()
        if (self.helper.resolve() != self.helper
                or hashlib.sha256(self.helper.read_bytes()).hexdigest() != self.digest):
            raise Stop("denied", "Unexpected launch helper")
        guard()
        with subprocess.Popen([str(self.helper)], cwd="/", env={"PATH": "/usr/bin:/bin"},
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              start_new_session=True) as process:
            try:
                if target.operation == executor.TOOL:
                    guard()
                else:
                    dispatch()
                process.stdin.write(f"{target.operation}\n{target.name}\n".encode("ascii"))
                process.stdin.close()
                while process.poll() is None:
                    guard()
                    time.sleep(0.04)
                guard()
                expected = b"parent-verified\n" if target.operation == executor.TOOL else b"verified\n"
                return process.returncode == 0 and process.stdout.read(32) == expected
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=1)


class NativeActions:
    def __init__(self, journal, launcher):
        self.log = journal
        self.launcher = launcher
        self.pending = None

    def _revision(self):
        return self.log.db.execute(
            "SELECT COALESCE(MAX(seq),0) FROM events WHERE state IN ('granted','revoked')"
        ).fetchone()[0]

    def _authorize(self, plan):
        executor.authenticate()
        plan.target.validate()
        if executor.workspace_identity() != plan.owner or self._revision() != plan.revision:
            raise Stop("revoked", "Local authorization changed")
        if plan.target.operation == executor.TOOL:
            if self.log.permission() != plan.grant:
                raise Stop("revoked", "Workspace permission changed")
            executor.authorize(executor.Action(executor.TOOL, executor.ROOT), plan.grant)

    def propose(self, target):
        self.reject("superseded")
        target.validate()
        task = uuid4().hex
        with self.log.db:
            self.log.db.execute("BEGIN IMMEDIATE")
            plan = Proposal(task, uuid4().hex, target, executor.workspace_identity(),
                            self.log.permission() if target.operation == executor.TOOL else None,
                            self._revision(), time.monotonic() + LIFETIME, time.time() + LIFETIME)
            try:
                self._authorize(plan)
            except Stop:
                self.log.log(task, "denied", target.audit())
                return None
            self.log.log(task, "planned", target.audit())
        self.pending = plan
        return plan.wire()

    def reject(self, reason="rejected"):
        plan, self.pending = self.pending, None
        if plan:
            with self.log.db:
                self.log.log(plan.task, "expired" if plan.expired() else reason, "Native approval discarded")

    def approve(self, ids, pulse):
        plan, self.pending = self.pending, None
        log = self.log
        if not plan or ids != {"plan_id": plan.task, "approval_id": plan.approval}:
            with log.db:
                log.log(None, "denied", "No matching single-use native approval")
            return "task.failed"
        dispatched = False
        deadline = time.monotonic() + 20

        def guard():
            pulse()
            if time.monotonic() >= deadline:
                raise Stop("timed_out", "Native action timed out")
            if not dispatched and plan.expired():
                raise Stop("expired", "Native approval expired")
            self._authorize(plan)
            log.check_cancel(plan.task)

        def mark():
            nonlocal dispatched
            guard()
            dispatched = True

        def dispatch():
            with log.db:
                log.db.execute("BEGIN IMMEDIATE")
                guard()
                log.log(plan.task, "dispatching", plan.target.audit())
            mark()

        with log.exclusive() as held:
            if not held:
                with log.db:
                    log.log(plan.task, "denied", "Executor busy")
                return "task.failed"
            try:
                log.start(plan.task, confirmed=True)
                guard()
                recorded = log.db.execute("SELECT detail FROM events WHERE task=? AND state='planned'",
                                          (plan.task,)).fetchall()
                if recorded != [(plan.target.audit(),)]:
                    raise Stop("denied", "Native preview mismatch")
                with log.db:
                    log.log(plan.task, "approved", "One native approval for this target")
                if plan.target.operation == executor.TOOL:
                    if self.launcher.open(plan.target, guard, dispatch) is not True:
                        raise Stop("denied", "Could not authenticate the native app")
                    user = executor.authenticate()
                    editor = VSCode(Path(user.pw_dir), user.pw_name, log.directory)
                    _, evidence = executor.Executor(log, editor).workspace(plan.task, guard, False, mark)
                else:
                    verified = self.launcher.open(plan.target, guard, dispatch)
                    if verified is not True or not dispatched:
                        raise Stop("unknown", "Missing independent launch evidence")
                    evidence = ("Default browser accepted URL. Page load unverified"
                                if plan.target.operation == "web.open" else "Registered application running")
                with log.db:
                    log.db.execute("BEGIN IMMEDIATE")
                    guard()
                    log.finish(plan.task, "succeeded", evidence)
                return "task.verified"
            except FAILURES as exc:
                state = exc.state if isinstance(exc, Stop) else "failed"
                with log.db:
                    log.finish(plan.task, "unknown" if dispatched else state,
                               f"Native {state}. " + ("Effect unverified" if dispatched else "No dispatch"))
                if dispatched:
                    return "task.unknown"
                return "task.canceled" if state == "canceled" else "task.failed"
