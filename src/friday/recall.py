"""Resolve explicit personal references locally, without sending stored values to a model."""

import re
from dataclasses import dataclass

from .journal import Stop
from .memory import Access, MemoryReader, SENSITIVE


@dataclass(frozen=True)
class Recall:
    intents: tuple[str, ...]
    source: str
    access: Access
    revisions: tuple[int, ...]


class Context:
    """One conversation's temporary sample choice and its read-only retrieval boundary."""

    def __init__(self, reader: MemoryReader):
        self.reader = reader
        self._temporary = None

    def set_sample(self, name):
        access = self.reader.access()
        if not access or access.mode != "write":
            raise Stop("denied", "Session preferences require memory write access")
        if name not in ("sine", "pendulum", None):
            raise Stop("denied", "Choose pendulum or sine")
        self._temporary = (access, name) if name else None

    def temporary(self):
        if self._temporary and self.reader.access() != self._temporary[0]:
            self._temporary = None
        return self._temporary[1] if self._temporary else None

    def validate(self, recall):
        if not recall:
            return
        if self.reader.access() != recall.access:
            raise Stop("revoked", "Memory access changed. Request a new preview")
        if recall.source == "temporary" and self.temporary() != recall.intents[0]:
            raise Stop("revoked", "Session preference changed. Request a new preview")
        if not self.reader.current(recall.revisions):
            raise Stop("revoked", "A remembered fact changed or expired. Request a new preview")
        if recall.source == "history":
            latest = self.reader.last_task()
            if not latest or latest.revision != recall.revisions[0]:
                raise Stop("revoked", "Task history changed. Request a new preview")

    def resolve(self, request: str):
        if not request.isascii() or not request.isprintable() or len(request) > 400:
            return None
        if SENSITIVE.search(request) or re.match(r"(?i)^\s*(remember|forget|memorize)\b", request):
            raise Stop("denied", "Use typed memory commands. Never enter credentials")
        text = " ".join(request.lower().strip(" .!?").split())
        text = re.sub(r"^(?:friday,? )?(?:please )?", "", text)
        access = self.reader.access()
        if not access:
            if (text.startswith(("run ", "repeat ")) or "preferred " in text or "usual " in text
                    or re.match(r"(open|check) ai_rd in (?!(?:vs code|vscode|visual studio code)\b)", text)):
                raise Stop("denied", "Personal references require memory read access")
            return None

        def fact(kind, name):
            item = self.reader.exact(kind, name)
            if not item:
                raise Stop("clarify", "No active confirmed match. Check friday memory list")
            return item

        match = re.fullmatch(r"(?:run|start|use) (?:my )?(?:workflow (.+)|(.+) workflow)", text)
        if match:
            record = fact("workflow", match[1] or match[2])
            return Recall(tuple(record.value.split(",")), "saved workflow", access, (record.revision,))
        if text in ("repeat last task", "repeat my last task", "repeat the last task"):
            record = self.reader.last_task()
            if not record:
                raise Stop("clarify", "No remembered completed task")
            return Recall(tuple(record.value.split(",")), "history", access, (record.revision,))

        if re.fullmatch(r"(?:inspect|summarize|analyze) (?:(?:the|my) )?"
                        r"(?:(?:preferred|usual|default) )?(?:sample|data|dataset)", text):
            sample = self.temporary()
            if sample:
                return Recall((sample,), "temporary", access, ())
            record = self.reader.exact("preference", "sample")
            if record:
                return Recall((record.value,), "confirmed preference", access, (record.revision,))
            return None

        match = re.fullmatch(r"(open|check) (?:my )?([a-z_]+(?: [a-z]+)?)"
                             r"(?: in (?:my )?([a-z]+(?: [a-z]+)?))?", text)
        if not match:
            return None
        operation, project, app = match.groups()
        refs = []
        if project in ("project", "usual project", "preferred project", "default project"):
            record = self.reader.exact("preference", "project")
            if not record:
                return None
            refs.append(record.revision)
        elif project not in ("ai_rd", "ai rd", "ai_rd project", "ai_rd workspace"):
            record = self.reader.exact("project", project)
            if not record:
                return None
            refs.append(record.revision)
        if app and app not in ("vs code", "vscode"):
            if app in ("preferred editor", "usual editor", "default editor"):
                refs.append(fact("preference", "editor").revision)
            else:
                refs.append(fact("app", app).revision)
        if refs:
            return Recall((operation,), "confirmed registration", access, tuple(refs))
        return None
