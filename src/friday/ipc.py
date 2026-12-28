"""FRIDAY v1 worker-side protocol. No planner, permissions or executor access."""

import json
import math
import os
import re
import select
import stat
import time
import uuid
from dataclasses import dataclass

MAX_BODY = 65536
MAX_SEQUENCE = 4096
SCOPES = {"workspace", "research", "microphone", "memory.read", "memory.write"}
STEPS = {
    ("vscode.preflight", "AI_RD"), ("vscode.open_folder", "AI_RD"),
    ("research.inspect", "pendulum"), ("research.inspect", "sine"),
}


def app_query(name):
    """A bounded name only. Neither paths nor launch options cross this boundary."""
    return (type(name) is str and 1 <= len(name) <= 100 and len(name.encode("utf-8", "replace")) <= 300
            and name == name.strip() and not name.startswith("-") and ".." not in name
            and any(c.isalnum() for c in name)
            and all(c.isalnum() or c in " ._+-()'" for c in name))


def website(target):
    """Canonical public-style HTTPS names and simple paths. Never a command or search."""
    if (type(target) is not str or len(target) > 200 or not re.fullmatch(
            r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}"
            r"(?:/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)*/?", target)):
        return False
    host = target[8:].split("/")[0]
    return (not any(label.startswith("xn--") for label in host.split("."))
            and host.split(".")[-1] not in {"local", "localhost", "internal", "home", "lan",
                                           "onion", "arpa", "invalid", "test", "example"})


TASK_END = {"task.verified", "task.failed", "task.unknown", "task.canceled"}
PERMISSIONS = {"permission.status", "permission.request", "permission.revoke"}


class ProtocolError(Exception):
    """The entire connection must be discarded. Never echo the offending data."""


def _require(condition):
    if not condition:
        raise ProtocolError("Invalid IPC message or state")


def _object(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _invalid_number(_):
    raise ProtocolError("Invalid IPC number")


def _fields(obj, *keys):
    _require(type(obj) is dict and obj.keys() == set(keys))


def _id(value):
    _require(type(value) is str and re.fullmatch("[0-9a-f]{32}", value))


def _text(value):
    _require(type(value) is str and 1 <= len(value) <= 400 and not value.isspace())
    _require(all(ord(c) >= 32 and not 127 <= ord(c) <= 159
                 and not 0xD800 <= ord(c) <= 0xDFFF for c in value))


def _submission(body):
    source = body.get("source")
    if source == "voice":
        _fields(body, "source", "text", "confidence")
        scores = body["confidence"]
        _require(type(scores) is list and 1 <= len(scores) <= 128)
        for score in scores:
            _require(type(score) in (int, float) and 0 <= score <= 1 and math.isfinite(score))
    else:
        _fields(body, "source", "text")
        _require(source == "text")
    _text(body["text"])


def _preview(body):
    _fields(body, "plan_id", "approval_id", "approval_required", "steps")
    _id(body["plan_id"])
    _id(body["approval_id"])
    _require(body["approval_required"] is True)
    steps = body["steps"]
    _require(type(steps) is list and 1 <= len(steps) <= 4)
    seen = set()
    for step in steps:
        if type(step) is dict and step.get("operation") == "app.open":
            _fields(step, "operation", "target", "identity")
            _require(type(step["identity"]) is str and re.fullmatch("[a-f0-9]{64}", step["identity"]))
        else:
            _fields(step, "operation", "target")
        pair = (step["operation"], step["target"])
        _require(all(type(item) is str for item in pair))
        single = ((pair[0] == "app.open" and app_query(pair[1]))
                  or (pair[0] == "web.open" and website(pair[1])))
        _require((pair in STEPS or (single and len(steps) == 1)) and pair not in seen)
        seen.add(pair)


@dataclass(frozen=True)
class Command:
    request_id: str
    kind: str
    payload: dict


class _PipeTransport:
    """One owner per pair of inherited, anonymous pipe ends. No buffering past a frame."""

    def __init__(self, reader: int, writer: int, timeout: float = 5):
        _require(0 < timeout <= 60 and reader != writer)
        for fd in (reader, writer):
            _require(stat.S_ISFIFO(os.fstat(fd).st_mode))
            os.set_inheritable(fd, False)
            os.set_blocking(fd, False)
        self.reader = reader
        self.writer = writer
        self.timeout = timeout

    @staticmethod
    def _wait(fd, event, deadline):
        poller = select.poll()
        poller.register(fd, event)
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not poller.poll(math.ceil(remaining * 1000)):
            raise ProtocolError("IPC timeout")

    def _read(self, count, deadline):
        result = bytearray()
        while len(result) < count:
            self._wait(self.reader, select.POLLIN, deadline)
            try:
                chunk = os.read(self.reader, count - len(result))
            except BlockingIOError:
                continue
            if not chunk:
                raise ProtocolError("Unexpected end of IPC stream")
            result.extend(chunk)
        return result

    def read(self):
        deadline = time.monotonic() + self.timeout
        size = int.from_bytes(self._read(4, deadline), "big")
        _require(0 < size <= MAX_BODY)
        body = self._read(size, deadline)
        return json.loads(body.decode("utf-8"), object_pairs_hook=_object,
                          parse_constant=_invalid_number)

    def write(self, obj):
        body = json.dumps(obj, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode("utf-8")
        _require(0 < len(body) <= MAX_BODY)
        data = memoryview(len(body).to_bytes(4, "big") + body)
        deadline = time.monotonic() + self.timeout
        while data:
            self._wait(self.writer, select.POLLOUT, deadline)
            try:
                written = os.write(self.writer, data)
            except BlockingIOError:
                continue
            _require(written > 0)
            data = data[written:]


class WorkerChannel:
    """Single foreground request. On failure, never resume on the same pipes.

    The caller owns and must close the two descriptors on return or failure.
    Metadata kept for matching replies is independent of mutable caller data.
    """

    def __init__(self, reader: int, writer: int, *, timeout: float = 5):
        self._pipe = _PipeTransport(reader, writer, timeout)
        self._session = None
        self._ids = set()
        self._incoming = self._outgoing = 0
        self._pending = None
        self._preview = None
        self._started = self._canceling = False
        self.closed = False

    def _reserve(self, value):
        _id(value)
        _require(value not in self._ids)
        self._ids.add(value)

    def _send(self, request_id, kind, body):
        self._outgoing += 1
        _require(self._outgoing <= MAX_SEQUENCE)
        self._pipe.write(dict(version=1, session_id=self._session, request_id=request_id,
                              sequence=self._outgoing, type=kind, payload=body))

    def receive(self) -> Command:
        """Accept a command. The initial hello automatically emits ready."""
        _require(not self.closed)
        self.closed = True  # fail closed even on interruption
        try:
            obj = self._pipe.read()
            _fields(obj, "version", "session_id", "request_id", "sequence", "type", "payload")
            _require(type(obj["version"]) is int and obj["version"] == 1)
            self._incoming += 1
            _require(type(obj["sequence"]) is int
                     and obj["sequence"] == self._incoming <= MAX_SEQUENCE)
            self._reserve(obj["request_id"])
            cmd = Command(obj["request_id"], obj["type"], obj["payload"])
            _require(type(cmd.kind) is str and type(cmd.payload) is dict)
            if self._session is None:
                _require(cmd.kind == "session.hello")
                _fields(cmd.payload)
                self._reserve(obj["session_id"])
                self._session = obj["session_id"]
                fresh = uuid.uuid4().hex
                self._reserve(fresh)
                self._send(cmd.request_id, "session.ready", {"session_id": fresh})
                self._session = fresh
            else:
                _require(obj["session_id"] == self._session)
                self._command(cmd)
            self.closed = cmd.kind == "session.shutdown"
            return cmd
        except (OSError, ValueError, RecursionError):
            raise ProtocolError("Invalid IPC input or transport failure") from None

    def _command(self, cmd):
        kind, body = cmd.kind, cmd.payload
        if kind == "session.shutdown":
            _fields(body)
            return
        if kind == "task.cancel":
            _fields(body, "task_id")
            _require(self._pending and self._pending[1] == "plan.approve"
                     and body["task_id"] == self._pending[2] and not self._canceling)
            self._canceling = True
            return
        _require(self._pending is None)
        subject = None
        if kind == "session.ping":
            _fields(body)
        elif kind == "conversation.submit":
            _submission(body)
            self._preview = None
        elif kind in ("plan.approve", "plan.reject"):
            _require(self._preview is not None)
            plan, approval, deadline = self._preview
            self._preview = None
            if kind == "plan.reject":
                _fields(body, "plan_id")
                _require(body["plan_id"] == plan)
                return
            _fields(body, "plan_id", "approval_id")
            _require(body["plan_id"] == plan and body["approval_id"] == approval
                     and time.monotonic() < deadline)
            subject = plan
            self._started = self._canceling = False
        elif kind in PERMISSIONS:
            _fields(body, "scope")
            subject = body["scope"]
            _require(type(subject) is str and subject in SCOPES)
            if kind != "permission.status":
                self._preview = None
        else:
            raise ProtocolError("Unknown IPC command")
        self._pending = (cmd.request_id, kind, subject)

    def reply(self, request_id: str, kind: str, body: dict):
        """Check direction, schema and lifecycle before writing a response."""
        _require(not self.closed)
        self.closed = True
        try:
            _require(self._pending is not None and type(kind) is str and type(body) is dict)
            expected, command, subject = self._pending
            _require(request_id == expected)
            terminal = True
            if kind == "protocol.error":
                _fields(body, "code")
                _require(body["code"] in ("denied", "unavailable", "invalid_state")
                         and not self._started)
            elif command == "session.ping" and kind == "session.pong":
                _fields(body)
            elif command == "conversation.submit" and kind == "plan.preview":
                _preview(body)
                self._reserve(body["plan_id"])
                self._reserve(body["approval_id"])
                self._preview = (body["plan_id"], body["approval_id"], time.monotonic() + 300)
            elif command == "conversation.submit" and kind in ("conversation.reply", "conversation.clarify"):
                _fields(body, "text")
                _text(body["text"])
            elif command in PERMISSIONS and kind == "permission.changed":
                _fields(body, "scope", "allowed")
                _require(body["scope"] == subject and type(body["allowed"]) is bool)
            elif command == "plan.approve" and kind in TASK_END | {"task.started", "task.progress"}:
                _fields(body, "task_id")
                _require(body["task_id"] == subject)
                if kind == "task.started":
                    _require(not self._started)
                    self._started = True
                else:
                    _require(self._started or kind in ("task.failed", "task.canceled"))
                _require(not self._canceling or kind != "task.verified")
                terminal = kind in TASK_END
            else:
                raise ProtocolError("Unexpected IPC event")
            self._send(request_id, kind, body)
            if terminal:
                self._pending = None
                self._started = self._canceling = False
            self.closed = False
        except (OSError, ValueError, RecursionError):
            raise ProtocolError("Invalid IPC output or transport failure") from None
