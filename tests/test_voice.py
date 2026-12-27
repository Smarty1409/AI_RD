"""Stage 12 uses only synthetic input and a private test journal. No live microphone."""

import json
import os
import subprocess
import sys
import time
import wave
from types import SimpleNamespace

import pytest

pytest.importorskip("termios")
from friday import executor, speech, voice
from friday.journal import Journal, Stop
from friday.memory import Memory
from friday.workflow import Workflow


def transcript(text, scores=(0.93, 0.88)):
    return json.dumps({"text": text, "confidence": scores}).encode()


@pytest.fixture
def flow(tmp_path, monkeypatch):
    monkeypatch.setattr(executor, "authenticate", lambda: None)
    monkeypatch.setattr(executor, "workspace_identity", lambda: "registered")
    journal = Journal(tmp_path.resolve() / "private")
    try:
        yield Workflow(executor.Executor(journal, None))
    finally:
        journal.db.close()


@pytest.fixture
def args(tmp_path):
    return SimpleNamespace(file=tmp_path / "command.wav", seconds=7, wake=True,
                           silent=False, speaker="Daniel", rate=165)


@pytest.fixture
def terminal(monkeypatch):
    def configure(*lines):
        it = iter(lines)
        monkeypatch.setattr(voice, "sys", SimpleNamespace(
            stdin=SimpleNamespace(isatty=lambda: True, fileno=lambda: 0),
            stdout=SimpleNamespace(isatty=lambda: True)))
        monkeypatch.setattr(voice.termios, "tcflush", lambda *_: None)
        monkeypatch.setattr("builtins.input", lambda _: next(it))
    return configure


@pytest.fixture
def fake_audio(monkeypatch):
    spoken = []
    monkeypatch.setattr(speech, "build", lambda helper, guard: helper.touch())
    monkeypatch.setattr(speech, "read_pcm", lambda path: b"synthetic")
    monkeypatch.setattr(speech, "speak", lambda text, speaker, rate, guard: spoken.append(text))
    return spoken


@pytest.mark.parametrize("name", ["AIRD", "AI RD", "A I R D", "A.I.R.D.", "AI_RD"])
def test_english_variants(name):
    text = speech.decode(transcript(f"Hey, Friday, open my {name} project in V S Code!"), True)
    assert speech.spoken_request(text) == "open my AI_RD project in VS Code"


@pytest.mark.parametrize("text", [
    "Okay Friday, open AI_RD", "Friday, open AI_RD", "They said Hey Friday, open AI_RD",
    "Hey Fridayish open AI_RD", "Hey Friday", "Hey Friday\nrun", "",
])
def test_prefix_required_and_anchored(text):
    with pytest.raises(Stop) as exc:
        speech.decode(transcript(text), True)
    assert exc.value.state == "clarify"


def test_no_fuzzy_correction_or_partial_acceptance():
    assert speech.decode(transcript("Open AIRD."), False) == "Open AI_RD"
    assert speech.spoken_request("Open AI_RD and VS Code") == "Open AI_RD in VS Code"
    for text in ("open ARD and VS Code", "open AI_RD and VS Cove",
                 "open AI_RD and VS Code then delete files"):
        assert speech.spoken_request(text) == text


@pytest.mark.parametrize("scores", [None, [], [True], [1.1], [float("nan")], ["0.9"],
                                    [0.19, 1, 1, 1], [0.65, 0.75], [-1], [float("inf")]])
def test_low_or_missing_confidence_never_plans(scores):
    with pytest.raises(Stop, match="repeat"):
        speech.decode(transcript("Hey Friday open AI_RD", scores), True)


@pytest.mark.parametrize("raw", [b"{}", b"no", b"[]", b"null", b"\xff"])
def test_malformed_output(raw):
    with pytest.raises(Stop):
        speech.decode(raw, False)


@pytest.mark.parametrize("word", ["run", "confirm", "yes", "retry", "approve", "my password is example"])
def test_audio_cannot_approve_or_supply_secrets(word):
    with pytest.raises(Stop) as exc:
        speech.decode(transcript("Hey Friday, " + word), True)
    assert exc.value.state == "denied" and "example" not in str(exc.value)


@pytest.mark.parametrize("code,state", [
    (10, "failed"), (11, "denied"), (12, "clarify"), (13, "failed"), (14, "canceled"), (-9, "failed"),
])
def test_native_failures_are_closed(code, state, monkeypatch):
    monkeypatch.setattr(speech, "child", lambda *a, **kw: (code, b"private"))
    with pytest.raises(Stop) as exc:
        speech.recognize("helper", lambda: None, pcm=b"data", seconds=4, wake=True)
    assert exc.value.state == state and "private" not in exc.value.detail


def write_wave(path, rate=16000, channels=1, width=2, frames=16000):
    with wave.open(str(path), "wb") as stream:
        stream.setparams((channels, width, rate, 0, "NONE", ""))
        stream.writeframes(bytes(frames * channels * width))


@pytest.mark.parametrize("changes", [
    {"rate": 8000}, {"channels": 2}, {"width": 1}, {"frames": 0}, {"frames": 192001},
])
def test_reject_wrong_wave_formats(args, changes):
    write_wave(args.file, **changes)
    with pytest.raises(Stop):
        speech.read_pcm(args.file)


def test_bounded_pcm_rejects_corruption_links_and_pipes(args):
    write_wave(args.file, frames=192000)
    assert len(speech.read_pcm(args.file)) == 384000
    link = args.file.with_suffix(".link")
    link.symlink_to(args.file)
    pipe = args.file.with_suffix(".pipe")
    os.mkfifo(pipe)
    for path in (link, pipe):
        with pytest.raises(Stop):
            speech.read_pcm(path)
    for data in (args.file.read_bytes()[:-1], b"bad", bytes(524289)):
        args.file.write_bytes(data)
        with pytest.raises(Stop):
            speech.read_pcm(args.file)


def test_file_preview_no_mic_no_approval_no_raw_audit(flow, args, monkeypatch, fake_audio, capsys):
    flow.log.grant("registered")
    monkeypatch.setattr(voice, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: False)))
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Read piped approval"))

    def recognize(argv, guard, data, progress):
        assert argv[1:] == ["pcm"] and not progress and data == b"synthetic"
        return 0, transcript("Hey Friday, please open my AIRD project in VS Code")

    monkeypatch.setattr(speech, "child", recognize)
    assert voice.dialog(args, flow, lambda: False) == 0
    assert "Preview only" in capsys.readouterr().out and not flow.pending
    events = flow.log.recent()
    assert "please open" not in str(events) and "dispatching" not in str(events)
    assert any(row[2] == "canceled" for row in events)
    assert fake_audio == ["Preview only. I could open A I R D in V S Code."]


@pytest.mark.parametrize("granted,verified", [(False, False), (True, False), (True, True)])
def test_spoken_demo_obeys_execution_and_verification(flow, args, monkeypatch, terminal,
                                                      fake_audio, capsys, granted, verified):
    if granted:
        flow.log.grant("registered")
    terminal("run", "quit")
    calls = []
    flow.runner.editor = SimpleNamespace(
        preflight=lambda guard: calls.append("check"),
        launch=lambda root, guard: calls.append("launch"),
        verify=lambda root, guard: calls.append("verify") or verified)
    monkeypatch.setattr(speech, "child", lambda *a, **kw:
                        (0, transcript("Hey Friday, open my A I R D project in V S Code.")))
    assert voice.dialog(args, flow, lambda: False) == 0
    assert calls == (["check", "launch", "verify"] if granted else [])
    assert ("Verified all steps" in capsys.readouterr().out) == verified
    assert ("A I R D is open in V S Code." in fake_audio) == verified
    assert "Type run" in fake_audio[0]


def test_clarification_then_typed_target(flow, args, fake_audio, terminal, monkeypatch):
    terminal("AI_RD", "cancel", "quit")
    monkeypatch.setattr(speech, "child", lambda *a, **kw: (0, transcript("Hey Friday open my project")))
    voice.dialog(args, flow, lambda: False)
    assert "Which workspace" in fake_audio[0] and "Type run" in fake_audio[1]
    assert not flow.pending


def test_voice_memory_recall_does_not_grant_sample_access(flow, args, fake_audio):
    memory = Memory(flow.log)
    memory.grant("write")
    memory.save("preference", "sample", "pendulum")
    request = speech.decode(transcript("Hey Friday, inspect my preferred sample"), True)
    voice.preview(args, flow, request)
    assert flow.pending.source == "confirmed preference"
    with pytest.raises(Stop, match="research"):
        flow.confirm()
    flow.log.grant_samples("registered")
    voice.preview(args, flow, request)
    memory.revoke()
    with pytest.raises(Stop, match="Memory access changed"):
        flow.confirm()


@pytest.mark.parametrize("text", ["Hey Friday delete files", "Hey Friday grant permission",
                                  "Hey Friday open AI_RD then upload data", "Hey Friday run"])
def test_unauthorized_speech_has_no_effect(flow, args, fake_audio, terminal, monkeypatch, text):
    terminal("run", "quit")
    flow.log.grant("registered")
    monkeypatch.setattr(speech, "child", lambda *a, **kw: (0, transcript(text)))
    voice.dialog(args, flow, lambda: False)
    assert not flow.pending and "step_started" not in str(flow.log.recent())


def test_uncertain_take_invalidates_previous_preview(flow, args, fake_audio, terminal, monkeypatch,
                                                    tmp_path, capsys):
    terminal()
    task = flow.prepare("open AI_RD").task
    monkeypatch.setattr(speech, "child", lambda *a, **kw:
                        (0, transcript("Hey Friday open AI_RD", [0.1])))
    with pytest.raises(Stop, match="repeat"):
        voice.hear(args, flow, tmp_path / "speech")
    assert flow.pending is None and flow.log.last_state(task) == "canceled"
    assert "Heard" not in capsys.readouterr().out


def test_no_mic_without_keypress_and_grant(flow, args, fake_audio, terminal, monkeypatch, tmp_path):
    args.file = None
    monkeypatch.setattr(speech, "child", lambda *a, **kw: pytest.fail("Accessed microphone"))
    monkeypatch.setattr(voice, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: False)))
    with pytest.raises(Stop, match="interactive"):
        voice.dialog(args, flow, lambda: False)
    terminal()
    for grant in (None, "wrong"):
        if grant:
            flow.log.grant_microphone(grant)
        with pytest.raises(Stop, match="Microphone off"):
            voice.hear(args, flow, tmp_path / "speech")
    flow.log.grant_microphone("registered")
    terminal("quit")
    voice.dialog(args, flow, lambda: False)


@pytest.mark.parametrize("mode", ["revoke", "replace", "global", "cancel", "interrupt"])
def test_recording_stops_on_change(flow, args, fake_audio, terminal, monkeypatch, mode, capsys):
    terminal("", "quit")
    args.file = None
    log = flow.log
    log.grant_microphone("registered")
    log.grant("registered")
    other = Journal(log.directory)

    def record(argv, guard, data, progress):
        assert progress and argv[1:] == ["listen", "7"] and data == b""
        guard()
        if mode == "global":
            other.revoke()
        elif mode == "cancel":
            other.cancel(other.db.execute("SELECT task FROM active").fetchone()[0])
        elif mode == "interrupt":
            raise KeyboardInterrupt
        else:
            other.revoke_microphone()
            if mode == "replace":
                other.grant_microphone("registered")
        # Even a valid final transcription cannot race a revocation at completion.
        return 0, transcript("Hey Friday open AIRD")

    monkeypatch.setattr(speech, "child", record)
    try:
        voice.dialog(args, flow, lambda: False)
    finally:
        other.db.close()
    out = capsys.readouterr().out
    assert "Capture ended" in out and "Heard" not in out and not flow.pending
    assert not log.db.execute("SELECT * FROM active").fetchone()
    assert bool(log.permission()) == (mode != "global")
    assert log.recent()[-1][2] == ("canceled" if mode in ("cancel", "interrupt") else "revoked")


def test_speech_does_not_join_two_sentences():
    result = speech.decode(transcript("Check A.I.R.D. Open it."), False)
    assert result == "Check AI_RD. Open it"


def test_literal_underscore_from_live_trial_is_supported_without_guessing(flow):
    for phrase in ("AI underscore RD", "A I underscore R D"):
        text = speech.decode(transcript(f"Open {phrase} in VS Code"), False)
        assert text == "Open AI_RD in VS Code"
        assert flow.prepare(text).plan.intents == ("open",)
    for name in ("ARD", "ARRD"):
        text = speech.decode(transcript(f"Open my {name} project in VS Code"), False)
        assert "Which workspace" in flow.prepare(text)
        flow.discard()


@pytest.mark.parametrize("reason", ["interrupt", "timeout", "cancel"])
def test_speech_interrupt_kills_child_and_recovers(flow, args, monkeypatch, reason):
    flow.prepare("open AI_RD")
    pid = []
    original = subprocess.Popen

    def playback(argv, **kw):
        assert argv == ["/usr/bin/say", "-v", "Daniel", "-r", "165"]
        process = original([sys.executable, "-c", "import time; time.sleep(10)"], **kw)
        pid.append(process.pid)
        return process

    def canceled():
        if pid and reason == "interrupt":
            raise KeyboardInterrupt
        return bool(pid and reason == "cancel")

    monkeypatch.setattr(speech.subprocess, "Popen", playback)
    flow.canceled = canceled
    flow.timeout = 0.15 if reason == "timeout" else 3
    start = time.monotonic()
    voice.reply(args, flow, "Test.")
    assert pid and time.monotonic() - start < 2
    with pytest.raises(ProcessLookupError):
        os.kill(pid[0], 0)
    assert not flow.pending and not flow.log.db.execute("SELECT * FROM active").fetchone()
    flow.canceled = lambda: False
    assert flow.prepare("Check AI_RD").plan.intents == ("check",)


@pytest.mark.parametrize("phase", ["recognition", "microphone"])
def test_cancel_audio_in_progress(flow, args, tmp_path, phase, terminal, monkeypatch, fake_audio):
    terminal()
    if phase == "microphone":
        args.file = None
        flow.log.grant_microphone("registered")
    original = subprocess.Popen
    pid = []

    def native(*a, **kw):
        process = original([sys.executable, "-c", "import time; time.sleep(10)"], **kw)
        pid.append(process.pid)
        return process

    monkeypatch.setattr(speech.subprocess, "Popen", native)
    flow.timeout = 0.2
    with pytest.raises(Stop) as exc:
        voice.hear(args, flow, tmp_path / "speech")
    assert exc.value.state == "timed_out" and pid
    with pytest.raises(ProcessLookupError):
        os.kill(pid[0], 0)
    assert flow.log.recent()[-1][2] == "timed_out"


def test_progress_is_visible_without_native_diagnostics(capsys):
    code, result = speech.child([sys.executable, "-c",
        "import sys,time; print('LISTENING',file=sys.stderr); time.sleep(.13);"
        "print('private',file=sys.stderr); print('CLOSED',file=sys.stderr); print('ok')"],
        lambda: None, progress=True)
    out = capsys.readouterr().out
    assert code == 0 and result.strip() == b"ok"
    assert out.count("microphone ON") == 1 and out.count("Microphone OFF") == 1
    assert "private" not in out


def test_tts_failure_keeps_review_available(flow, args, monkeypatch, terminal):
    terminal()
    monkeypatch.setattr(speech, "child", lambda *a, **kw: (1, b""))
    voice.preview(args, flow, "check AI_RD")
    assert args.silent and flow.pending


def test_natural_two_step_request_still_requires_grants(flow, args, fake_audio, terminal, monkeypatch):
    terminal("run", "quit")
    flow.log.grant_samples("registered")
    monkeypatch.setattr(speech, "child", lambda *a, **kw:
                        (0, transcript("Hey Friday inspect the pendulum sample then open AI_RD")))
    voice.dialog(args, flow, lambda: False)
    assert "then open" in fake_audio[0]
    assert not flow.results and "step_started" not in str(flow.log.recent())


def test_cannot_feed_confirmation_from_a_pipe(flow, args, monkeypatch):
    flow.prepare("check AI_RD")
    monkeypatch.setattr(voice, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: False)))
    with pytest.raises(Stop, match="interactive"):
        voice.confirm(args, flow)


def test_setup_failure_is_recoverable(flow, args, monkeypatch, tmp_path):
    monkeypatch.setattr(speech, "child", lambda *a, **kw: (1, b""))
    with pytest.raises(Stop, match="Swift"):
        voice.hear(args, flow, tmp_path / "speech")
    assert flow.log.recent()[-1][2] == "failed"
    assert flow.prepare("Check AI_RD").plan.intents == ("check",)


def test_voice_flags_and_limits(flow, args):
    args.rate = 999
    with pytest.raises(Stop, match="speech rate"):
        voice.dialog(args, flow, lambda: False)
    for options in (["--help"], ["--seconds", "13"], ["--speaker", "unknown"]):
        result = subprocess.run([sys.executable, "-m", "friday", "voice", *options],
                                capture_output=True, timeout=10)
        assert result.returncode == (0 if options[0] == "--help" else 2)


def test_regrant_during_compilation_does_not_start_capture(flow, args, terminal, monkeypatch, tmp_path):
    args.file = None
    terminal()
    flow.log.grant_microphone("registered")

    def compile_helper(helper, guard):
        flow.log.revoke_microphone()
        flow.log.grant_microphone("registered")

    monkeypatch.setattr(speech, "build", compile_helper)
    monkeypatch.setattr(speech, "recognize", lambda *a, **kw: pytest.fail("Capture started"))
    with pytest.raises(Stop) as exc:
        voice.hear(args, flow, tmp_path / "speech")
    assert exc.value.state == "revoked"


def test_cli_scope_and_status_across_connections(tmp_path, monkeypatch, capsys):
    from friday import __main__ as cli

    (tmp_path / "Library/Application Support").mkdir(parents=True)
    user = SimpleNamespace(pw_dir=str(tmp_path.resolve()), pw_name="test")
    monkeypatch.setattr(executor, "authenticate", lambda: user)
    monkeypatch.setattr(executor, "workspace_identity", lambda: "test")
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="darwin", stderr=sys.stderr))

    def command(*words):
        monkeypatch.setattr(sys, "argv", ["friday", *words])
        assert cli.main() == 0
        return capsys.readouterr().out

    assert "Microphone grant • inactive" in command("status")
    command("grant", "--memory", "read")
    command("grant", "--microphone")
    command("revoke", "--research")
    assert "Microphone grant • active" in command("status")
    command("revoke", "--microphone")
    status = command("status")
    assert "Microphone grant • inactive" in status and "Personal memory • read" in status
    command("grant", "--microphone")
    command("revoke")
    assert command("status").count("inactive") == 4
