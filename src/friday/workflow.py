"""Preview, confirm and execute bounded conversational plans on the local executor."""

import hashlib
import json
import math
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ai_rd.analysis import inspect_csv

from . import executor
from .journal import Stop
from .memory import Access, Memory, MemoryReader
from .planning import Draft, Plan, interpret
from .recall import Context, Recall

# The training sample and pendulum example are the entire read-only research surface.
SAMPLES = {
    "pendulum": ("pendulum.csv", "length_m", "period_s",
                 "7609cbf44846445d3acdb99b278c5b1093a60c6c08eb4720f525442098e08d2a"),
    "sine": ("sine-train.csv", "radians", "signal",
             "7fbe7195404e6ae6a9d98601ec2c7346f26d8918beebf46c8a55bf266173866b"),
}


def inspect_sample(target, guard):
    guard()
    if target not in SAMPLES:
        raise Stop("denied", "Unregistered sample")
    name, x, y, digest = SAMPLES[target]
    # Open relative to the registered directory, without following a replaced link.
    folder = os.open(executor.ROOT / "examples", os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Stop("denied", "Expected a regular bundled sample")
            payload = stream.read(4097)
    finally:
        os.close(folder)
    if hashlib.sha256(payload).hexdigest() != digest:
        raise Stop("denied", "Bundled sample changed. Inspection refused")
    guard()
    # Give the original path-based inspector exactly the bytes we just validated.
    with tempfile.NamedTemporaryFile() as snapshot:
        snapshot.write(payload)
        snapshot.flush()
        result = inspect_csv(Path(snapshot.name), x, y)
    guard()
    return (f"{target} • {result.rows} rows, mean {x} {result.x.mean:.6g}, "
            f"mean {y} {result.y.mean:.6g}, Pearson r {result.pearson_r:.6g}")


@dataclass(frozen=True)
class Preview:
    task: str
    plan: Plan
    source: str
    grants: tuple
    expires: float
    recall: Recall | None = None
    history_access: Access | None = None

    def audit(self):
        return json.dumps({"source": self.source, "steps": self.plan.report()}, separators=(",", ":"))


def grants(log, plan):
    editor = any(k in ("check", "open") for k in plan.intents)
    samples = any(k in SAMPLES for k in plan.intents)
    return (log.permission() if editor else None, log.sample_permission() if samples else None,
            log.youtube_permission() if plan.channel else None)


def authorize_plan(log, preview):
    if type(preview.plan) is not Plan:
        raise Stop("denied", "Invalid plan")
    steps = preview.plan.steps()
    if grants(log, preview.plan) != preview.grants:
        raise Stop("revoked", "Permission changed after preview. Request a new plan")
    editor, research, media = preview.grants
    for step in steps:
        if step.tool in ("vscode.preflight", executor.TOOL) and step.target == "AI_RD":
            executor.authorize(executor.Action(executor.TOOL, executor.ROOT), editor)
        elif step.tool == "research.inspect" and step.target in SAMPLES:
            if not research or research[0] != executor.workspace_identity():
                raise Stop("denied", "Sample inspection needs a separate 'friday grant --research'")
        elif step.tool == "youtube.play_latest" and step.target == preview.plan.channel:
            if not media or media[:2] != (executor.workspace_identity(), step.target):
                raise Stop("denied", "Review the exact channel before using 'friday grant --youtube @handle'")
        else:
            raise Stop("denied", "Unknown tool or target")


class Workflow:
    """Per-conversation state. Only canonical plan and action events go to disk."""

    def __init__(self, runner, *, model=None, strict=False, timeout=None, canceled=lambda: False,
                 started=None):
        self.media_timeout = 60 if timeout is None else timeout
        timeout = 20 if timeout is None else timeout
        if not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise Stop("denied", "Timeout must be greater than zero and at most 120 seconds")
        self.runner, self.log = runner, runner.journal
        self.model, self.strict, self.timeout = model, strict, timeout
        self.canceled, self.started = canceled, started
        self.question = self.pending = self.remaining = None
        self.context = Context(MemoryReader(self.log))
        self.results = []

    @contextmanager
    def _active(self, task, *, confirming=False, playback=False):
        # The media adapter enforces the ordinary startup deadline separately.
        deadline = time.monotonic() + (self.media_timeout + 7200 if playback else self.timeout)
        log = self.log

        def guard():
            if self.canceled():
                raise Stop("canceled", "Interrupted by operator")
            if time.monotonic() >= deadline:
                raise Stop("timed_out", "Task deadline reached")
            executor.authenticate()
            log.check_cancel(task)

        with log.exclusive() as held:
            if not held:
                with log.db:
                    log.log(task, "denied", "Executor busy")
                raise Stop("denied", "Another local task is active")
            log.start(task, confirmed=confirming)
            try:
                if self.started:
                    self.started(task)
                guard()
                yield guard
            except (Stop, KeyboardInterrupt, OSError, ValueError, sqlite3.Error,
                    subprocess.SubprocessError) as exc:
                if isinstance(exc, Stop):
                    failure = exc
                elif isinstance(exc, KeyboardInterrupt):
                    failure = Stop("canceled", "Interrupted by operator")
                else:
                    failure = Stop("failed", "Local planning or execution failed")
                if confirming:
                    if self.dispatched:
                        failure = Stop(failure.state, failure.detail + ". Workspace state unverified")
                    with log.db:
                        if self.in_progress:
                            log.log(task, "step_stopped", f"{self.in_progress} {failure.state}")
                        log.log(task, "stopped", f"{len(self.results)} steps verified. Remaining steps stopped")
                with log.db:
                    log.finish(task, failure.state, failure.detail)
                raise failure from None

    def discard(self):
        if self.pending:
            with self.log.db:
                self.log.db.execute("BEGIN IMMEDIATE")
                if self.log.last_state(self.pending.task) == "planned":
                    self.log.log(self.pending.task, "canceled", "Preview discarded")
        self.pending = self.question = self.remaining = None

    def prepare(self, request, *, preview_only=False):
        """Planning needs no grant and never launches or reads an example."""
        task = uuid4().hex
        question, remaining = self.question, self.remaining
        self.discard()
        with self._active(task) as guard:
            recall = None
            if request.strip().lower() == "retry":
                if not remaining:
                    raise Stop("denied", "No safe retry. Check the last outcome and make a fresh request")
                draft = Draft(remaining, "retry")
            elif question:
                draft = question.answer(request)
            else:
                recall = self.context.resolve(request)
                if recall:
                    draft = Draft(recall.intents, recall.source)
                else:
                    draft = interpret(request, guard, self.model, strict=self.strict)
            with self.log.db:
                self.log.db.execute("BEGIN IMMEDIATE")
                guard()
                if draft.question():
                    self.log.finish(task, "clarify", draft.question())
                    self.question = draft
                    return draft.question()
                plan = Plan(draft.intents, draft.channel)
                plan.steps()
                self.context.validate(recall)
                preview = Preview(task, plan, draft.source, grants(self.log, plan), time.monotonic()+300,
                                  recall, self.context.reader.access())
                state = "preview_only" if preview_only else "planned"
                self.log.finish(task, state, preview.audit())
            if not preview_only:
                self.pending = preview
            return preview

    def confirm(self, *, keyboard=False):
        preview = self.pending
        if not preview:
            raise Stop("denied", "No plan awaiting confirmation")
        self.pending = self.remaining = None
        self.results = []
        self.dispatched = False
        self.in_progress = None
        task, log = preview.task, self.log
        media = bool(preview.plan.channel)
        with self._active(task, confirming=True, playback=media) as check:
            if media and (keyboard is not True or not sys.stdin.isatty() or not sys.stdout.isatty()):
                raise Stop("denied", "YouTube requires typing run in an interactive terminal after review")
            if time.monotonic() >= preview.expires:
                raise Stop("denied", "Plan expired. Request a new preview")
            recorded = log.db.execute("SELECT detail FROM events WHERE task=? AND state='planned'",
                                      (task,)).fetchone()
            if recorded != (preview.audit(),):
                raise Stop("denied", "Plan differs from recorded preview")

            def guard():
                check()
                self.context.validate(preview.recall)
                authorize_plan(log, preview)

            def dispatched():
                self.dispatched = True

            steps = preview.plan.steps()
            try:
                guard()  # Check every grant before the first effect.
                completed = set()
                for step in steps:
                    if not completed.issuperset(step.depends_on):
                        raise Stop("denied", "Unverified dependency")
                    with log.db:
                        guard()
                        log.log(task, "step_started", f"{step.id} {step.tool} {step.target}")
                    self.in_progress = step.id
                    if step.tool == "research.inspect":
                        detail = inspect_sample(step.target, guard)
                    elif step.tool == "youtube.play_latest":
                        from .youtube import play

                        def verified(evidence):
                            with log.db:
                                guard()
                                log.log(task, "playing", evidence)

                        detail = play(log.directory, step.target, guard, self.media_timeout, verified)
                    else:
                        dry = step.tool == "vscode.preflight"
                        _, detail = self.runner.workspace(task, guard, dry, dispatched)
                        if dry:
                            detail = "VS Code and workspace checks passed. No launch"
                    with log.db:
                        log.db.execute("BEGIN IMMEDIATE")
                        guard()
                        log.log(task, "step_verified", f"{step.id} {step.tool} {step.target}")
                    self.results.append(detail)
                    self.in_progress = None
                    self.dispatched = False
                    completed.add(step.id)
                with log.db:
                    log.db.execute("BEGIN IMMEDIATE")
                    guard()
                    if not media:
                        Memory(log).completed(preview.plan.intents, preview.history_access)
                    log.finish(task, "succeeded", f"Verified all {len(steps)} steps")
            except (Stop, OSError, ValueError, subprocess.SubprocessError) as exc:
                # Recovery always creates a new preview. Never replay a completed step
                # or guess whether an editor launch took effect.
                if not media and not preview.recall and not self.dispatched and (
                    not isinstance(exc, Stop) or exc.state in ("failed", "denied")
                ):
                    self.remaining = preview.plan.intents[len(self.results):]
                raise
        return tuple(self.results)
