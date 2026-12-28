"""Use only test-owned databases and simulated launch evidence. Never launch apps."""

import json
import os
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl")
from friday import executor, ipc, native_actions, worker
from friday.journal import Journal, Stop
from friday.native_actions import NativeActions, Target, explicit_target
from friday.native_chat import NativeChat

CALC = Target("app.open", "Calculator")
WEB = Target("web.open", "https://example.com/research/notes")
CODE = Target(executor.TOOL, "AI_RD")


class FakeLaunch:
    evidence = True

    def __init__(self):
        self.calls = []

    identity = "e" * 64

    def resolve(self, name):
        return self.identity

    def open(self, target, guard, dispatch, identity=None):
        guard()
        assert identity == (self.identity if target.operation == "app.open" else None)
        if target.operation == executor.TOOL:
            return True  # the bridge only attests the parent for this operation
        dispatch()
        self.calls.append(target)
        guard()
        return self.evidence


@pytest.fixture
def local(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    (home / "Library/Application Support").mkdir(parents=True)
    monkeypatch.setattr(executor, "authenticate", lambda: SimpleNamespace(pw_dir=str(home), pw_name="fixture"))
    monkeypatch.setattr(executor, "workspace_identity", lambda: "test-workspace")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("Real subprocess forbidden"))
    journal = Journal(home / "Library/Application Support/FRIDAY")
    launcher = FakeLaunch()
    try:
        yield NativeActions(journal, launcher), journal, launcher
    finally:
        journal.db.close()


def ids(preview):
    return {key: preview[key] for key in ("plan_id", "approval_id")}


def states(journal):
    return [row[0] for row in journal.db.execute("SELECT state FROM events ORDER BY seq")]


@pytest.mark.parametrize("text,expected", [
    ("Open Calculator", CALC), ("launch the TextEdit app", Target("app.open", "TextEdit")),
    ("Please open AI_RD in Visual Studio Code.", CODE),
    ("Open website https://example.com/research/notes", WEB),
    ("Open https://www.apple.com/", Target("web.open", "https://www.apple.com/")),
    ("run calculator", None), ("launch terminal", Target("app.open", "terminal")), ("open it", None),
    ("FRIDAY, open WhatsApp.", Target("app.open", "WhatsApp")),
    ("Hey FRIDAY please start Discord!", Target("app.open", "Discord")),
    ("Launch Spotify.", Target("app.open", "Spotify")),
    ("Open Google Chrome.", Target("app.open", "Google Chrome")),
    ("Open VS Code.", Target("app.open", "VS Code")),
    ("Open my browser", Target("app.open", "my browser")),
    ("open Editor ID 2abcdef12345", Target("app.open", "Editor ID 2abcdef12345")),
    ("Open -a Calculator", None), ("Open $(date)", None), ("Open ../Editor", None),
    ("Launch Foo\nBar", None), ("Open Foo | sh", None), ("Open Foo > text", None),
    ("Check AI_RD then open it", None), ("Open calculator; date", None),
    ("Open /Applications/Calculator.app", None), ("Open Calculator or TextEdit", None),
    ("Open Calculator then open AI_RD", None), ("Open AI_RD in VS Code && echo yes", None),
])
def test_explicit_targets(text, expected):
    assert explicit_target(text) == expected


@pytest.mark.parametrize("url", [
    "http://example.org", "file:///etc/passwd", "javascript://example.org",
    "https://me:pw@example.org", "https://example.org?token=test", "https://example.org/#frag",
    "https://example.org:443", "https://127.0.0.1", "https://[::1]", "https://localhost",
    "https://machine.local", "https://gateway.internal", "https://example.org/../admin",
    "https://example.org/%0a", "https://example.org//foo", "https://xn--example.com",
    "https://аpple.com", "https://example.org\\admin", "https://example.org/;date",
    "https://example.org/" + "a" * 201,
])
def test_unsafe_web_targets_rejected(url):
    assert not ipc.website(url)
    with pytest.raises(Stop):
        Target("web.open", url).validate()
    with pytest.raises(ipc.ProtocolError):
        ipc._preview(dict(plan_id="a"*32, approval_id="b"*32, approval_required=True,
                          steps=[dict(operation="web.open", target=url)]))


@pytest.mark.parametrize("target", [CALC, WEB])
def test_single_use_and_audit(local, target):
    actions, journal, fake = local
    proposal = actions.propose(target)
    assert fake.calls == []
    ipc._preview(proposal)
    assert actions.approve(ids(proposal), lambda: None) == "task.verified"
    assert states(journal) == ["planned", "checking", "approved", "dispatching", "succeeded"]
    assert actions.approve(ids(proposal), lambda: None) == "task.failed"
    assert fake.calls == [target]
    audit = repr(journal.recent())
    assert proposal["approval_id"] not in audit and "/research/notes" not in audit


@pytest.mark.parametrize("failure", ["reject", "expired", "wall", "wrong", "target", "revoke",
                                     "revoked_then_restored", "busy", "cancel", "timeout", "authentication"])
def test_fail_closed_before_dispatch(local, failure, monkeypatch):
    actions, journal, fake = local
    proposal = actions.propose(CALC)
    choice = ids(proposal)
    if failure == "reject":
        actions.reject()
    elif failure == "expired":
        actions.pending = replace(actions.pending, deadline=0)
    elif failure == "wall":
        actions.pending = replace(actions.pending, wall_deadline=0)
    elif failure == "wrong":
        choice["approval_id"] = "b"*32
    elif failure == "target":
        actions.pending = replace(actions.pending, target=WEB)
    elif failure == "revoke":
        journal.revoke()
    elif failure == "revoked_then_restored":
        journal.revoke()
        journal.grant("test-workspace")
    elif failure == "authentication":
        def denied():
            raise Stop("denied", "Account changed")
        monkeypatch.setattr(executor, "authenticate", denied)
    elif failure == "busy":
        with journal.exclusive():
            assert actions.approve(choice, lambda: None) == "task.failed"
        assert fake.calls == []
        return

    def pulse():
        if failure == "cancel":
            raise Stop("canceled", "Canceled")
        if failure == "timeout":
            monkeypatch.setattr(native_actions.time, "monotonic", lambda: float("inf"))

    assert actions.approve(choice, pulse) == ("task.canceled" if failure == "cancel" else "task.failed")
    assert fake.calls == [] and actions.pending is None
    assert "succeeded" not in states(journal)
    assert not journal.db.execute("SELECT * FROM active").fetchall()


@pytest.mark.parametrize("evidence", [False, None, 1])
def test_attempt_is_not_success(local, evidence):
    actions, log, fake = local
    fake.evidence = evidence
    proposal = actions.propose(CALC)
    assert actions.approve(ids(proposal), lambda: None) == "task.unknown"
    assert fake.calls == [CALC] and states(log)[-1] == "unknown"


def test_after_dispatch_cancel_is_unknown(local):
    actions, log, fake = local
    proposal = actions.propose(WEB)

    def pulse():
        if fake.calls:
            raise Stop("canceled", "Interrupted")

    assert actions.approve(ids(proposal), pulse) == "task.unknown"
    assert states(log)[-1] == "unknown"


def test_stage9_grant_generation_and_live_workspace_verification(local, monkeypatch):
    actions, log, fake = local
    assert actions.propose(CODE) is None
    log.grant("test-workspace")
    stale = actions.propose(CODE)
    log.grant("test-workspace")
    assert actions.approve(ids(stale), lambda: None) == "task.failed"
    calls = []
    editor = SimpleNamespace(preflight=lambda guard: calls.append("preflight"),
                             launch=lambda root, guard: calls.append(root),
                             verify=lambda root, guard: True)
    monkeypatch.setattr(native_actions, "VSCode", lambda *args: editor)
    assert actions.approve(ids(actions.propose(CODE)), lambda: None) == "task.verified"
    assert calls == ["preflight", executor.ROOT]
    editor.verify = lambda root, guard: False
    assert actions.approve(ids(actions.propose(CODE)), lambda: None) == "task.unknown"
    assert fake.calls == []


def test_only_direct_text_not_memory_or_chat_confirmation(local):
    _, log, fake = local
    chat = NativeChat(launcher=fake)
    try:
        kind, body = chat.respond("Open Calculator")
        assert kind == "plan.preview" and body["steps"] == [
            {"operation": "app.open", "target": "Calculator", "identity": fake.identity}]
        assert chat.respond("yes")[0] == "conversation.reply"
        assert chat.actions.pending is None
        log.grant("test-workspace")
        assert chat.respond("check AI_RD")[0] == "conversation.reply"
        assert chat.respond("open it")[0] == "conversation.reply"
        assert chat.respond("Open AI_RD in VS Code")[0] == "plan.preview"
        assert chat.respond("run")[0] == "conversation.reply"
        assert fake.calls == []
    finally:
        chat.close()


def test_replayed_approval_cannot_cross_worker_session(local):
    actions, log, fake = local
    old = actions.propose(CALC)
    replacement = NativeActions(log, fake)
    replacement.propose(WEB)
    assert replacement.approve(ids(old), lambda: None) == "task.failed"
    assert not fake.calls


@pytest.mark.parametrize("cancel", [False, True])
def test_worker_ipc_approval_and_duplicate(local, monkeypatch, cancel):
    _, log, fake = local
    chat = NativeChat(launcher=fake)
    generated = iter(("a"*32, "b"*32, "c"*32))
    monkeypatch.setattr("friday.ipc.uuid.uuid4", lambda: SimpleNamespace(hex=next(generated)))
    monkeypatch.setattr(native_actions, "uuid4", lambda: SimpleNamespace(hex=next(generated)))
    reader, sender = os.pipe()
    recipient, writer = os.pipe()
    try:
        commands = [
            ("session.hello", {}),
            ("conversation.submit", {"source": "text", "text": "Open Calculator"}),
            ("plan.approve", {"plan_id": "b"*32, "approval_id": "c"*32}),
        ]
        for index, (kind, payload) in enumerate(commands, 1):
            data = json.dumps(dict(version=1, session_id=("d" if index == 1 else "a")*32,
                                   request_id=f"{index:032x}", sequence=index, type=kind, payload=payload)).encode()
            os.write(sender, len(data).to_bytes(4, "big") + data)
        # Deliver the duplicate only after the terminal event.
        original = ipc.WorkerChannel.reply
        def reply(self, rid, event, body):
            original(self, rid, event, body)
            if cancel and event == "task.started":
                packet = json.dumps(dict(version=1, session_id="a"*32, request_id=f"{4:032x}",
                                         sequence=4, type="task.cancel", payload={"task_id": "b"*32})).encode()
                os.write(sender, len(packet).to_bytes(4, "big") + packet)
            if event in ("task.verified", "task.canceled"):
                os.write(sender, len(data).to_bytes(4, "big") + data)
        monkeypatch.setattr(ipc.WorkerChannel, "reply", reply)
        assert worker.serve(reader, writer, chat=chat) == 2
        os.set_blocking(recipient, False)
        replies = []
        for _ in range(4):
            size = int.from_bytes(os.read(recipient, 4))
            replies.append(json.loads(os.read(recipient, size)))
        terminal = "task.canceled" if cancel else "task.verified"
        assert [r["type"] for r in replies] == ["session.ready", "plan.preview", "task.started", terminal]
        assert fake.calls == ([] if cancel else [CALC])
        assert states(log)[-1] == ("canceled" if cancel else "succeeded")
    finally:
        chat.close()
        for fd in (reader, sender, recipient, writer):
            os.close(fd)


@pytest.mark.parametrize("identity", [None, False, "g"*64, "a"*63, "a"*65, "a"*64+"\n"])
def test_invalid_identity_never_enters_wire(local, identity):
    actions, _, fake = local
    step = (proposal := actions.propose(CALC))["steps"][0]
    if identity is None:
        del step["identity"]
    else:
        step["identity"] = identity
    with pytest.raises(ipc.ProtocolError):
        ipc._preview(proposal)
    assert not fake.calls


@pytest.mark.parametrize("result", [b"missing\n", b"unverified\n", b"choices Which copy?\n", b"garbage\n"])
def test_lookup_failure_never_creates_authority(local, tmp_path, monkeypatch, result):
    actions, log, fake = local
    helper = native_actions.MacLauncher(tmp_path / "helper", "test")
    monkeypatch.setattr(helper, "_check", lambda: None)
    def lookup(argv, **kwargs):
        assert argv == [str(helper.helper)]
        assert kwargs["input"] == b"app.lookup\nmy browser\n"
        assert kwargs["timeout"] == 12 and "shell" not in kwargs
        return SimpleNamespace(returncode=0, stdout=result)
    monkeypatch.setattr(subprocess, "run", lookup)
    actions.launcher = helper
    with pytest.raises(Stop) as error:
        actions.propose(Target("app.open", "my browser"))
    assert error.value.state == "clarify"
    assert not fake.calls and not actions.pending and states(log) == ["denied"]


@pytest.mark.parametrize("reply", [b"", b"verified\n", b"f"*64+b"\n", b"e"*64+b"\n"])
def test_live_preflight_requires_exact_fresh_identity(local, tmp_path, monkeypatch, reply):
    actions, log, fake = local
    proposal = actions.propose(CALC)
    helper = native_actions.MacLauncher(tmp_path / "helper", "test")
    monkeypatch.setattr(helper, "_check", lambda: None)
    actions.launcher = helper
    input_fd, write_fd = os.pipe()
    read_fd, output_fd = os.pipe()
    matching = reply == (fake.identity + "\n").encode()
    os.write(output_fd, reply + (b"verified\n" if matching else b""))
    os.close(output_fd)
    class Probe:
        stdin = os.fdopen(write_fd, "wb")
        stdout = os.fdopen(read_fd, "rb")
        returncode = 0
        def poll(self):
            return self.returncode
        def __enter__(self):
            return self
        def __exit__(self, *_):
            self.stdin.close()
            self.stdout.close()
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: Probe())
    with os.fdopen(input_fd, "rb") as received:
        outcome = actions.approve(ids(proposal), lambda: None)
        packet = ("app.open\nCalculator\n" + fake.identity + "\n").encode()
        assert received.read() == packet + (b"1" if matching else b"")
    assert ("dispatching" in states(log)) == matching
    assert outcome == ("task.verified" if matching else "task.failed")


def test_registry_cannot_broaden_workspace_or_web_requests():
    assert explicit_target("Pleaſe open AI_RD in VS Code") is None
    assert explicit_target("Open Éditeur") == Target("app.open", "Éditeur")
    with pytest.raises(Stop):
        explicit_target("Pleaſe open https://example.com")


def test_preflight_cancel_cannot_release_dispatch():
    reader, writer = os.pipe()
    def cancel():
        raise Stop("canceled", "Interrupted while checking identity")
    try:
        with os.fdopen(reader, "rb") as stream:
            with pytest.raises(Stop) as error:
                native_actions.MacLauncher._confirm(SimpleNamespace(stdout=stream), "e"*64, cancel)
            assert error.value.state == "canceled"
    finally:
        os.close(writer)


def test_one_native_take_does_not_grant_the_cli_or_authorize_execution(local):
    _, journal, fake = local
    chat = NativeChat(launcher=fake)
    try:
        assert not chat.microphone("permission.status")
        assert chat.spoken("Open Calculator", [1])[0] == "protocol.error"
        assert chat.microphone("permission.request")
        assert chat.microphone("permission.status")
        assert journal.microphone_permission() is None
        kind, plan = chat.spoken("Open Calculator", [0.98, 1])
        assert kind == "plan.preview" and plan["approval_required"]
        assert not chat.microphone("permission.status")
        assert chat.spoken("yes", [1])[0] == "protocol.error"
        assert chat.microphone("permission.request")
        assert chat.spoken("yes", [1])[0] == "conversation.reply"
        assert not fake.calls and not chat.actions.pending
        assert chat.microphone("permission.request")
        assert not chat.microphone("permission.revoke")
        assert chat.spoken("Open Calculator", [1])[0] == "protocol.error"
    finally:
        chat.close()


@pytest.mark.parametrize("change", ["revoke", "timeout", "turn", "close"])
def test_take_lost_on_change(local, change, monkeypatch):
    _, journal, fake = local
    chat = NativeChat(launcher=fake)
    try:
        assert chat.microphone("permission.request")
        if change == "revoke":
            journal.revoke_microphone()
        elif change == "timeout":
            monkeypatch.setattr("friday.native_chat.time.monotonic", lambda: float("inf"))
        elif change == "turn":
            chat.respond("hello")
        else:
            chat.close()
        assert chat.spoken("Open Calculator", [1])[0] == "protocol.error"
        assert not fake.calls
    finally:
        chat.close()


@pytest.mark.parametrize("scores", [[], [0.19, 1, 1, 1], [0.7], [True], [float("nan")], [1]*129])
def test_no_proposal_for_uncertain_transcript(local, scores):
    _, _, fake = local
    chat = NativeChat(launcher=fake)
    try:
        assert chat.microphone("permission.request")
        assert chat.spoken("Open Calculator", scores)[0] == "conversation.clarify"
        assert not chat.actions.pending and not fake.calls
        assert not chat.microphone("permission.status")
    finally:
        chat.close()
