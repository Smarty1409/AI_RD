"""Exercise the real worker protocol over anonymous pipes without running tasks."""

import json
import os
import struct
import threading

import pytest

from friday import ipc

START, HELLO, SECOND, THIRD, PLAN, APPROVAL = (c * 32 for c in "abcdef")
TEXT = {"source": "text", "text": 'Open "AI_RD" 👋'}
VOICE = {"source": "voice", "text": "test", "confidence": [0, 0.8, 1]}
PREVIEW = {"plan_id": PLAN, "approval_id": APPROVAL, "approval_required": True,
           "steps": [{"operation": "vscode.open_folder", "target": "AI_RD"}]}
APPROVE = {"plan_id": PLAN, "approval_id": APPROVAL}
TASK = {"task_id": PLAN}


def message(kind="session.hello", rid=HELLO, sequence=1, session=START, body=None):
    return dict(version=1, session_id=session, request_id=rid, sequence=sequence,
                type=kind, payload={} if body is None else body)


def frame(payload):
    if isinstance(payload, dict):
        payload = json.dumps(payload, ensure_ascii=False).encode()
    return struct.pack(">I", len(payload)) + payload


class Connection:
    def __init__(self):
        self.rx, self.write = os.pipe()
        self.read, self.tx = os.pipe()
        self.channel = ipc.WorkerChannel(self.rx, self.tx, timeout=1)
        self.session = None

    def send(self, data):
        assert os.write(self.write, data) == len(data)

    def event(self):
        size, = struct.unpack(">I", os.read(self.read, 4))
        return json.loads(os.read(self.read, size))

    def connect(self):
        self.send(frame(message()))
        assert self.channel.receive() == ipc.Command(HELLO, "session.hello", {})
        ready = self.event()
        self.session = ready["payload"]["session_id"]
        assert self.session not in (START, HELLO)
        assert ready == message("session.ready", body={"session_id": self.session})

    def request(self, kind, body=None, rid=SECOND, seq=2):
        self.send(frame(message(kind, rid, seq, self.session, body)))
        return self.channel.receive()

    def preview(self):
        self.connect()
        self.request("conversation.submit", TEXT)
        self.channel.reply(SECOND, "plan.preview", PREVIEW)
        assert self.event() == message("plan.preview", SECOND, 2, self.session, PREVIEW)

    def rejected(self, data):
        self.send(data)
        with pytest.raises(ipc.ProtocolError):
            self.channel.receive()
        assert self.channel.closed
        with pytest.raises(ipc.ProtocolError):
            self.channel.receive()
        with pytest.raises(ipc.ProtocolError):
            self.channel.reply(SECOND, "session.pong", {})
        os.set_blocking(self.read, False)
        with pytest.raises(BlockingIOError):
            os.read(self.read, 1)


@pytest.fixture
def peer():
    connection = Connection()
    try:
        yield connection
    finally:
        for fd in (connection.rx, connection.write, connection.read, connection.tx):
            if fd is not None:
                os.close(fd)


def test_private_handshake_and_coalesced_frames(peer):
    peer.connect()
    assert not os.get_inheritable(peer.rx) and not os.get_inheritable(peer.tx)
    peer.send(frame(message("session.ping", SECOND, 2, peer.session)) +
              frame(message("session.shutdown", THIRD, 3, peer.session)))
    assert peer.channel.receive() == ipc.Command(SECOND, "session.ping", {})
    peer.channel.reply(SECOND, "session.pong", {})
    assert peer.event() == message("session.pong", SECOND, 2, peer.session)
    assert peer.channel.receive().kind == "session.shutdown"
    assert peer.channel.closed


def test_fragmented_maximum_frame(peer):
    body = json.dumps(message()).encode().ljust(65536, b" ")
    packet = frame(body)

    def fragments():
        for offset in range(0, len(packet), 3):
            peer.send(packet[offset:offset + 3])

    sender = threading.Thread(target=fragments)
    sender.start()
    try:
        assert peer.channel.receive().kind == "session.hello"
    finally:
        sender.join(timeout=2)
        assert not sender.is_alive()


@pytest.mark.parametrize("change", [
    {"version": True}, {"version": 1.0}, {"version": 2}, {"sequence": True}, {"sequence": 1.0},
    {"sequence": 0}, {"sequence": 2}, {"session_id": HELLO}, {"session_id": "??"},
    {"request_id": "A" * 32}, {"request_id": []}, {"type": "session.ready"}, {"type": []},
    {"payload": None}, {"payload": {"token": "x"}}, {"other": 1},
])
def test_bad_handshake(peer, change):
    peer.rejected(frame(message() | change))


@pytest.mark.parametrize("packet", [
    bytes(4), struct.pack(">I", 65537), b"\xff" * 4,
    frame(b"\xff"), frame(b"\xef\xbb\xbf{}"), frame(b"{}{}"), frame(b"[]"),
    frame(b"[" * 4096 + b"]" * 4096), frame(b'{"n":NaN}'),
    frame(json.dumps(message()).replace('"version": 1', '"version":1,"v\\u0065rsion":1').encode()),
    frame(json.dumps(message()).replace('"payload": {}', '"payload":{}, "payload":{}').encode()),
])
def test_bad_framing_and_json(peer, packet):
    peer.rejected(packet)


@pytest.mark.parametrize("data", [b"", b"\0\0\0", frame(message())[:-1]])
def test_eof_and_truncation(peer, data):
    peer.send(data)
    os.close(peer.write)
    peer.write = None
    with pytest.raises(ipc.ProtocolError):
        peer.channel.receive()
    assert peer.channel.closed


def test_partial_frame_deadline(peer):
    short = ipc.WorkerChannel(peer.rx, peer.tx, timeout=0.02)
    peer.send(b"\0")
    with pytest.raises(ipc.ProtocolError, match="timeout"):
        short.receive()
    assert short.closed


def test_reader_disconnected(peer):
    os.close(peer.read)
    peer.read = None
    peer.send(frame(message()))
    with pytest.raises(ipc.ProtocolError):
        peer.channel.receive()
    assert peer.channel.closed


def test_reject_regular_file(peer, tmp_path):
    with (tmp_path / "regular").open("wb") as target, pytest.raises(ipc.ProtocolError):
        ipc.WorkerChannel(peer.rx, target.fileno())


@pytest.mark.parametrize("change", [
    {"request_id": HELLO}, {"request_id": START}, {"sequence": 1}, {"sequence": 3},
    {"session_id": START}, {"type": "session.hello"}, {"type": "session.pong"},
    {"type": "shell.run"}, {"payload": {"command": "noop"}}, {"type": "task.verified"},
])
def test_invalid_or_stale_command(peer, change):
    peer.connect()
    peer.rejected(frame(message("session.ping", SECOND, 2, peer.session) | change))


def test_replayed_request_id_with_fresh_sequence(peer):
    peer.connect()
    peer.request("session.ping")
    peer.channel.reply(SECOND, "session.pong", {})
    peer.event()
    peer.rejected(frame(message("session.ping", SECOND, 3, peer.session)))


@pytest.mark.parametrize("kind,body", [
    ("conversation.submit", TEXT | {"text": " "}),
    ("conversation.submit", TEXT | {"text": "x" * 401}),
    ("conversation.submit", TEXT | {"text": "ok\x00"}),
    ("conversation.submit", TEXT | {"approved": True}),
    ("conversation.submit", TEXT | {"source": "model"}),
    ("conversation.submit", VOICE | {"confidence": []}),
    ("conversation.submit", VOICE | {"confidence": [True]}),
    ("conversation.submit", VOICE | {"confidence": [1.01]}),
    ("conversation.submit", VOICE | {"confidence": [-0.01]}),
    ("conversation.submit", VOICE | {"confidence": [1] * 129}),
    ("conversation.submit", VOICE | {"confidence": [float("nan")]}),
    ("permission.request", {"scope": "*"}), ("permission.revoke", {"scope": []}),
    ("permission.status", {"scope": "workspace", "allowed": True}),
    ("plan.approve", APPROVE), ("plan.reject", {"plan_id": PLAN}), ("task.cancel", TASK),
])
def test_bad_payload_and_unbound_commands(peer, kind, body):
    peer.connect()
    peer.rejected(frame(message(kind, SECOND, 2, peer.session, body)))


@pytest.mark.parametrize("replacement", [r'"text":"\ud800"', '"text":"ok","te\\u0078t":"ok"'])
def test_nested_duplicates_and_surrogates(peer, replacement):
    peer.connect()
    obj = message("conversation.submit", SECOND, 2, peer.session, {"source": "text", "text": "ok"})
    peer.rejected(frame(json.dumps(obj).replace('"text": "ok"', replacement).encode()))


@pytest.mark.parametrize("body", [VOICE, TEXT])
def test_text_round_trip_and_single_reply(peer, body):
    peer.connect()
    cmd = peer.request("conversation.submit", body)
    assert cmd.payload == body
    result = {"text": "Which project?"}
    peer.channel.reply(SECOND, "conversation.clarify", result)
    assert peer.event() == message("conversation.clarify", SECOND, 2, peer.session, result)
    with pytest.raises(ipc.ProtocolError):
        peer.channel.reply(SECOND, "conversation.reply", result)


@pytest.mark.parametrize("kind,body", [
    ("plan.preview", PREVIEW | {"approval_required": 1}),
    ("plan.preview", PREVIEW | {"steps": PREVIEW["steps"] * 2}),
    ("plan.preview", PREVIEW | {"steps": [{"operation": "vscode.open_folder", "target": "/tmp"}]}),
    ("plan.preview", PREVIEW | {"steps": [{"operation": "shell.run", "target": "AI_RD"}]}),
    ("plan.preview", PREVIEW | {"steps": []}), ("plan.preview", PREVIEW | {"approval_id": PLAN}),
    ("conversation.reply", {"text": "ok", "verified": True}), ("conversation.reply", {"text": "\ud800"}),
    ("task.verified", TASK), ("session.pong", {}), ("protocol.error", {"code": "arbitrary"}),
])
def test_invalid_outbound_never_written(peer, kind, body):
    peer.connect()
    peer.request("conversation.submit", TEXT)
    with pytest.raises(ipc.ProtocolError):
        peer.channel.reply(SECOND, kind, body)
    assert peer.channel.closed
    os.set_blocking(peer.read, False)
    with pytest.raises(BlockingIOError):
        os.read(peer.read, 1)


@pytest.mark.parametrize("kind", sorted(ipc.PERMISSIONS))
def test_permission_response_is_bound_to_scope_and_id(peer, kind):
    peer.connect()
    body = {"scope": "workspace"}
    cmd = peer.request(kind, body)
    cmd.payload["scope"] = "research"
    peer.channel.reply(SECOND, "permission.changed", body | {"allowed": False})
    assert peer.event()["payload"] == {"scope": "workspace", "allowed": False}
    peer.request(kind, body, THIRD, 3)
    with pytest.raises(ipc.ProtocolError):
        peer.channel.reply(SECOND, "permission.changed", body | {"allowed": False})


@pytest.mark.parametrize("change", [{"approval_id": "0" * 32}, {"plan_id": "1" * 32}, {"extra": True}])
def test_approval_must_match_preview(peer, change):
    peer.preview()
    peer.rejected(frame(message("plan.approve", THIRD, 3, peer.session, APPROVE | change)))


def test_expired_approval(peer, monkeypatch):
    peer.preview()
    later = ipc.time.monotonic() + 301
    monkeypatch.setattr(ipc.time, "monotonic", lambda: later)
    peer.rejected(frame(message("plan.approve", THIRD, 3, peer.session, APPROVE)))


def test_rejected_preview_cannot_be_used(peer):
    peer.preview()
    peer.request("plan.reject", {"plan_id": PLAN}, THIRD, 3)
    peer.rejected(frame(message("plan.approve", "1" * 32, 4, peer.session, APPROVE)))


@pytest.mark.parametrize("end", sorted(ipc.TASK_END))
def test_task_event_lifecycle_and_consumed_preview(peer, end):
    peer.preview()
    peer.request("plan.approve", APPROVE, THIRD, 3)
    for index, kind in enumerate(["task.started", "task.progress", end], 3):
        peer.channel.reply(THIRD, kind, TASK)
        assert peer.event() == message(kind, THIRD, index, peer.session, TASK)
    peer.rejected(frame(message("plan.approve", "1" * 32, 4, peer.session, APPROVE)))


@pytest.mark.parametrize("cancel", [False, True])
def test_no_verification_before_start_or_after_cancel(peer, cancel):
    peer.preview()
    peer.request("plan.approve", APPROVE, THIRD, 3)
    if cancel:
        peer.channel.reply(THIRD, "task.started", TASK)
        peer.event()
        peer.request("task.cancel", TASK, "1" * 32, 4)
    with pytest.raises(ipc.ProtocolError):
        peer.channel.reply(THIRD, "task.verified", TASK)
    assert peer.channel.closed


def test_worker_write_timeout(peer):
    short = ipc.WorkerChannel(peer.rx, peer.tx, timeout=0.05)
    for count in (4096, 1):
        with pytest.raises(BlockingIOError):
            for _ in range(65537):
                os.write(peer.tx, b"x" * count)
    peer.send(frame(message()))
    with pytest.raises(ipc.ProtocolError, match="timeout"):
        short.receive()
    assert short.closed


def test_outstanding_request_cannot_be_replaced(peer):
    peer.connect()
    peer.request("conversation.submit", TEXT)
    peer.rejected(frame(message("session.ping", THIRD, 3, peer.session)))


def test_session_bound_is_enforced(peer, monkeypatch):
    monkeypatch.setattr(ipc, "MAX_SEQUENCE", 2)
    peer.connect()
    peer.request("session.ping")
    peer.channel.reply(SECOND, "session.pong", {})
    peer.event()
    peer.rejected(frame(message("session.ping", THIRD, 3, peer.session)))


def test_worker_rejects_overflowed_confidence(peer):
    peer.connect()
    voice = json.dumps(message("conversation.submit", SECOND, 2, peer.session, VOICE))
    peer.rejected(frame(voice.replace("0.8", "1e999").encode()))
