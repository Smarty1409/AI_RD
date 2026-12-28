"""Offline conversation and a separate, explicit single-action proposal path."""

import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from . import executor
from .journal import Journal, Stop
from .memory import SENSITIVE
from .native_actions import NativeActions, explicit_target
from .planning import OPERATIONS
from .workflow import Preview, Workflow

HELP = ("I can preview AI_RD and VS Code tasks, plan sample summaries, and look up permitted "
        "preferences. Try “Check AI_RD, then open it” or “Summarize a sample”. Nothing runs here.")
NO_MEMORY = "I don't have permission to read memory for this workspace. Use FRIDAY’s CLI to review access."
NO_EXECUTION = "I can’t approve or run a task from a chat reply. Review a supported action and click Approve once."


def _reply(text):
    return "conversation.reply", {"text": text}


def _clarify(text):
    return "conversation.clarify", {"text": text}


def _error(code):
    return "protocol.error", {"code": code}


def _describe(preview):
    if preview.plan.channel:
        steps = [f"Find and play the latest eligible YouTube video from {preview.plan.channel}"]
    else:
        steps = [OPERATIONS[key][2] for key in preview.plan.intents]
    origin = f" using your {preview.source}" if preview.recall else ""
    ordered = "  ".join(f"{i}. {step}." for i, step in enumerate(steps, 1))
    return f"Preview{origin} • {ordered}  Nothing has been run."


class NativeChat:
    def __init__(self, *, verification_root=None, launcher=None):
        self.launcher = launcher
        self.actions = None
        self._verification_root = verification_root
        self._scratch = None
        self._journal = None
        self._flow = None
        self._last = None
        self._take = None

    def close(self):
        self._take = None
        self._flow = self._last = None
        if self.actions:
            self.actions.reject("disconnected")
            self.actions = None
        if self._journal is not None:
            self._journal.db.close()
            self._journal = None
        if self._scratch:
            self._scratch.cleanup()
            self._scratch = None

    def _planner(self, user):
        if self._flow is None:
            if self._verification_root is None:
                directory = Path(user.pw_dir) / "Library/Application Support/FRIDAY"
            else:
                self._scratch = tempfile.TemporaryDirectory(dir=self._verification_root,
                                                            prefix=f"chat-{os.getpid()}-")
                directory = Path(self._scratch.name)
            self._journal = Journal(directory)
            if self.launcher:
                self.actions = NativeActions(self._journal, self.launcher)
            # Workflow.prepare only needs a journal. Never construct an Executor
            # or expose confirm(), grant(), a model provider or a memory writer.
            self._flow = Workflow(SimpleNamespace(journal=self._journal), timeout=2)
        return self._flow

    def _clear(self):
        if self._flow:
            self._flow.discard()
        self._last = None

    @staticmethod
    def _memory(reader, field, query):
        access = reader.access()
        if not access:
            return _reply(NO_MEMORY)
        if field:
            record = reader.exact("preference", field)
            records = [record] if record else []
        else:
            records = reader.search(query or "preference", limit=3)
        if reader.access() != access or not reader.current([r.revision for r in records]):
            return _reply(NO_MEMORY)
        if not records:
            return _reply("No current match. Ask “What do you remember about …?” with a project or workflow name.")
        items = []
        for record in records:
            if record.kind == "history":
                items.append(f"Past task • {record.value}")
            else:
                items.append(f"{record.kind.capitalize()} • {record.name} = {record.value}")
        return _reply(". ".join(items) + ".")

    def microphone(self, kind):
        """One user-started native take. Never grant persistent CLI access."""
        if not self.launcher:
            return False
        try:
            self._planner(executor.authenticate())
            if kind != "permission.status":
                self.actions.reject("superseded")
                self._take = None
            if kind == "permission.revoke":
                return False
            owner = executor.workspace_identity()
            revision = self.actions._revision()
            if kind == "permission.request":
                with self._journal.db:
                    self._journal.log(None, "voice", "One bounded native microphone request")
                self._take = owner, revision, time.monotonic() + 25
            if self._take and self._take[:2] == (owner, revision) and time.monotonic() < self._take[2]:
                return True
        except (Stop, OSError, sqlite3.Error, ValueError):
            pass
        self._take = None
        return False

    def spoken(self, text, scores):
        allowed = self.microphone("permission.status")
        self._take = None
        if not allowed:
            return _error("denied")
        if (not 1 <= len(scores) <= 128 or any(type(x) not in (float, int) or not 0.20 <= x <= 1 for x in scores)
                or sum(scores) / len(scores) < 0.72):
            return _clarify("I didn’t catch that clearly. Try another take or type the request.")
        return self.respond(text)

    def respond(self, text):
        self._take = None
        try:
            user = executor.authenticate()
            if self.actions:
                self.actions.reject("superseded")
            return self._turn(user, text)
        except Stop as exc:
            self._clear()
            if exc.state == "clarify":
                return _clarify(exc.detail)
            if exc.state == "revoked" or "memory read access" in exc.detail.lower():
                return _reply(NO_MEMORY)
            return _error("denied" if exc.state == "denied" else "unavailable")
        except (sqlite3.Error, OSError, ValueError):
            self.close()
            return _error("unavailable")

    def _turn(self, user, text):
        key = " ".join(text.lower().strip(" .?!").split())
        if SENSITIVE.search(text):
            self._clear()
            return _error("denied")
        if key in ("cancel", "stop", "never mind", "start over"):
            self._clear()
            return _reply("I cleared the current plan and question. Nothing was run.")
        if key in ("hi", "hello", "hey", "hello friday", "hi friday", "hello, friday",
                   "hey friday", "who are you", "how are you"):
            return _reply("Hello! I’m FRIDAY. I can help plan local tasks. What would you like to do?")
        if key in ("help", "what can you do", "what can i ask you"):
            return _reply(HELP if not self.launcher else
                          "I can preview tasks, look up permitted preferences and open installed apps by name. "
                          "Try “Open WhatsApp”, “Open my browser”, "
                          "“Open AI_RD in VS Code” or “Open https://example.com”. Each launch requires your approval.")
        if key in ("thanks", "thank you"):
            return _reply("You’re welcome.")
        if key in ("run", "yes", "confirm", "approve", "execute", "run it", "do it", "go ahead"):
            return _reply(NO_EXECUTION)
        if key.startswith("run ") and "workflow" not in key.split():
            return _error("denied")
        if key in ("repeat the plan", "what was the plan", "what was my last plan"):
            if not self._last:
                return _reply("There is no previous plan in this conversation.")
            self._flow.context.validate(self._last.recall)
            return _reply(_describe(self._last))

        flow = self._planner(user)
        if self.actions and not flow.question:
            target = explicit_target(text)
            if target:
                self._clear()
                proposal = self.actions.propose(target)
                if proposal:
                    return "plan.preview", proposal
                if target.operation == executor.TOOL:
                    return _reply("Preview • Open AI_RD in VS Code. Nothing has been run. "
                                  "A current Stage 9 workspace grant is required.")
                return _error("denied")
        preference = re.fullmatch(r"what(?: is|'s) my (?:preferred|usual|default) (sample|editor|project)", key)
        lookup = re.fullmatch(r"what do you remember(?: about ([a-z0-9_ ]{1,60}))?", key)
        if preference or lookup:
            return self._memory(flow.context.reader, preference and preference[1], lookup and lookup[1])

        if key == "open it" and not flow.question and self._last and self._last.plan.intents[-1] == "check":
            flow.context.validate(self._last.recall)
            text = "Open AI_RD in VS Code"
        self._last = None
        result = flow.prepare(text, preview_only=True)
        if isinstance(result, Preview):
            flow.context.validate(result.recall)
            self._last = result
            return _reply(_describe(result))
        return _clarify(result)
