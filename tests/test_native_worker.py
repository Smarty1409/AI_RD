"""Stage 14A.3 isolation and service boundaries. No app or real grants required."""

import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from friday import worker

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("bootstrap", ROOT / "scripts/worker_bootstrap.py")
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)


def packet(kind, seq, session, body):
    data = json.dumps(dict(version=1, session_id=session, request_id=f"{seq:032x}",
                           sequence=seq, type=kind, payload=body)).encode()
    return len(data).to_bytes(4) + data


def test_real_service_has_no_action_or_memory_surface(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Worker attempted an out-of-scope operation")

    monkeypatch.setattr(worker.Workflow, "__init__", unexpected)
    monkeypatch.setattr(sqlite3, "connect", unexpected)
    monkeypatch.setattr(subprocess, "Popen", unexpected)
    monkeypatch.setattr(os, "system", unexpected)
    monkeypatch.setattr("friday.ipc.uuid.uuid4", lambda: type("ID", (), {"hex": "d" * 32}))
    session = "d" * 32
    requests = [
        ("session.hello", {}),
        ("conversation.submit", {"source": "text", "text": "Open my AI_RD project in VS Code"}),
        ("permission.request", {"scope": "workspace"}),
        ("permission.revoke", {"scope": "memory.read"}),
        ("permission.status", {"scope": "microphone"}),
        ("session.ping", {}),
        ("session.shutdown", {}),
    ]
    reader, write = os.pipe()
    read, writer = os.pipe()
    try:
        for i, (kind, payload) in enumerate(requests, 1):
            os.write(write, packet(kind, i, "a" * 32 if i == 1 else session, payload))
        assert worker.serve(reader, writer) == 0
        results = []
        for _ in range(len(requests) - 1):
            size = int.from_bytes(os.read(read, 4))
            results.append(json.loads(os.read(read, size)))
        assert [r["type"] for r in results] == ["session.ready"] + ["protocol.error"] * 4 + ["session.pong"]
        assert all(r["payload"] == {"code": "denied"} for r in results[1:5])
    finally:
        for fd in (reader, write, read, writer):
            os.close(fd)


@pytest.mark.parametrize("command", ["session.ping", "plan.approve", "task.verified"])
def test_no_command_before_handshake(command):
    reader, write = os.pipe()
    read, writer = os.pipe()
    try:
        os.write(write, packet(command, 1, "a" * 32, {}))
        assert worker.serve(reader, writer) == 2
        os.set_blocking(read, False)
        with pytest.raises(BlockingIOError):
            os.read(read, 1)
    finally:
        for fd in (reader, write, read, writer):
            os.close(fd)


def test_wrong_checkout_fails_before_ipc(tmp_path):
    assert worker.main(tmp_path) == 3


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path.resolve()
    for relative in (".venv/bin", ".venv/lib/python3.14/site-packages", "src/friday", "src/ai_rd"):
        (root / relative).mkdir(parents=True)
    (root / ".venv/pyvenv.cfg").write_text("home = test\n")
    (root / bootstrap.MARKER).write_text(str(root / "src") + "\n")
    for name in bootstrap.MODULES:
        path = name.replace(".", "/") + (".py" if "." in name else "/__init__.py")
        (root / "src" / path).write_text("pass\n")
    return root


@pytest.mark.parametrize("change", ["symlink", "writable", "wrong_marker", "pth_code", "missing"])
def test_reject_untrusted_worker_material(checkout, change):
    source = checkout / "src/friday/worker.py"
    if change == "symlink":
        copy = source.with_suffix(".copy")
        source.rename(copy)
        source.symlink_to(copy)
    elif change == "writable":
        source.chmod(0o666)
    elif change == "wrong_marker":
        (checkout / bootstrap.MARKER).write_text("/tmp/other\n")
    elif change == "pth_code":
        (checkout / bootstrap.MARKER).write_text(str(checkout / "src") + "\nimport untrusted\n")
    else:
        source.rename(source.with_suffix(".missing"))
    with pytest.raises((ValueError, OSError)):
        bootstrap.snapshot(checkout)


def test_snapshot_pins_only_declared_modules(checkout):
    original, data = bootstrap.snapshot(checkout)
    source = checkout / "src/friday/worker.py"
    source.write_text("raise AssertionError('modified code executed')\n")
    assert bootstrap.snapshot(checkout)[0] != original
    finder = bootstrap.PinnedSources(checkout, data)
    spec = finder.find_spec("friday.worker")
    module = importlib.util.module_from_spec(spec)
    finder.exec_module(module)  # executes the previously pinned "pass" only
    assert Path(module.__file__) == source
    with pytest.raises(ImportError):
        finder.find_spec("friday.unregistered")
    assert finder.find_spec("json") is None


def test_invalid_environment_cannot_issue_ready():
    result = subprocess.run([sys.executable, "-I", "-S", "-B", ROOT / "scripts/worker_bootstrap.py",
                             "--manifest"], cwd=ROOT, env={"PATH": "/unexpected"}, capture_output=True,
                            timeout=4)
    assert result.returncode == 3
    assert result.stdout == result.stderr == b""
