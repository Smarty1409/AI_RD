"""Mac-only deterministic execution. The proposal carries no permission."""

import hashlib
import math
import os
import pwd
import re
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .journal import Journal, Stop
from .vscode import VSCode

ROOT = Path(__file__).resolve().parents[2]
TOOL = "vscode.open_folder"
COMMAND = re.compile(
    r"(?:friday,? )?open (?:vs code and (?:my |the )?ai_rd (?:project|workspace)"
    r"|(?:my |the )?ai_rd(?: project| workspace)? in vs code)[.!]?",
    re.ASCII | re.IGNORECASE,
)


@dataclass(frozen=True)
class Action:
    tool: str
    folder: Path


def parse(command: str) -> Action:
    if len(command) > 160 or not command.isascii() or not command.isprintable():
        raise Stop("denied", "Expected one plain-text AI_RD command")
    if not COMMAND.fullmatch(command.strip()):
        raise Stop("denied", "Ambiguous or unsupported request. Try 'Open AI_RD in VS Code'")
    return Action(TOOL, ROOT)


def authenticate():
    uid = os.getuid()
    if (sys.platform != "darwin" or uid == 0 or os.geteuid() != uid
            or os.stat("/dev/console").st_uid != uid):
        raise Stop("denied", "Use the signed-in Mac console owner's account without sudo")
    return pwd.getpwuid(uid)


def workspace_identity() -> str:
    if (ROOT.name != "AI_RD" or not ROOT.is_dir() or ROOT.resolve() != ROOT
            or not (ROOT / "src/ai_rd/neural.py").is_file()
            or not (ROOT / "pyproject.toml").is_file()):
        raise Stop("denied", "Expected the registered AI_RD source checkout")
    info = ROOT.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise Stop("denied", "AI_RD must be owner-controlled and not group/world writable")
    key = (TOOL, str(ROOT), info.st_dev, info.st_ino, info.st_uid)
    return hashlib.sha256(repr(key).encode()).hexdigest()


def authorize(action: Action, grant):
    """Recheck the actual effect independently of the command parser."""
    if type(action) is not Action or action.tool != TOOL or action.folder != ROOT:
        raise Stop("denied", "Only the registered AI_RD workspace in VS Code is permitted")
    if grant is None or grant[0] != workspace_identity():
        raise Stop("denied", "No current grant for this checkout. Review it before granting access")


class Executor:
    def __init__(self, journal: Journal, editor: VSCode):
        self.journal, self.editor = journal, editor

    def run(self, command, *, timeout=20.0, dry_run=False, canceled=lambda: False, started=None):
        if not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise Stop("denied", "Timeout must be greater than zero and at most 120 seconds")
        deadline = time.monotonic() + timeout
        task = uuid4().hex
        log = self.journal
        with log.exclusive() as acquired:
            if not acquired:
                with log.db:
                    log.log(task, "denied", "Another local task is active")
                raise Stop("denied", "Another local task is active")
            log.start(task)
            dispatched = False
            try:
                if started:
                    started(task)
                authenticate()
                action = parse(command)
                grant = log.permission()
                authorize(action, grant)

                def guard():
                    if canceled():
                        raise Stop("canceled", "Interrupted by the local operator")
                    if time.monotonic() >= deadline:
                        raise Stop("timed_out", "Execution deadline reached")
                    authenticate()
                    log.check_cancel(task)
                    if log.permission() != grant:
                        raise Stop("revoked", "Local permission changed")
                    authorize(action, grant)

                guard()
                def mark_dispatch():
                    nonlocal dispatched
                    dispatched = True

                state, detail = self.workspace(task, guard, dry_run, mark_dispatch)
                with log.db:
                    log.db.execute("BEGIN IMMEDIATE")
                    guard()
                    log.finish(task, state, detail)
                return state, detail
            except (Stop, KeyboardInterrupt, OSError, ValueError, sqlite3.Error,
                    subprocess.SubprocessError) as exc:
                if isinstance(exc, Stop):
                    failure = exc
                elif isinstance(exc, KeyboardInterrupt):
                    failure = Stop("canceled", "Interrupted by the local operator")
                else:
                    failure = Stop("failed", "Local executor or editor check failed")
                if dispatched:
                    failure = Stop(failure.state, failure.detail + ". Workspace state unverified")
                with log.db:
                    log.finish(task, failure.state, failure.detail)
                raise failure from None

    def workspace(self, task, guard, dry_run, mark_dispatch):
        """Stage 9 and confirmed conversational plans share the same verified effect."""
        guard()
        self.editor.preflight(guard)
        if dry_run:
            return "dry_run", "Authorized preview only. No editor launch"
        log = self.journal
        with log.db:
            log.db.execute("BEGIN IMMEDIATE")
            guard()
            log.log(task, "dispatching", "Open AI_RD in VS Code")
        mark_dispatch()
        self.editor.launch(ROOT, guard)
        with log.db:
            guard()
            log.log(task, "verifying", "Checking live window and workspace folder")
        if self.editor.verify(ROOT, guard) is not True:
            raise Stop("unknown", "Missing live workspace evidence")
        return "succeeded", "Verified AI_RD open in the FRIDAY VS Code window"
