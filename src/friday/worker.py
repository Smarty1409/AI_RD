"""Native companion. Direct text proposals and explicit one-use decisions only."""

import os
import select
import signal
import sqlite3
import sys
import time
from pathlib import Path

from . import executor
from .ipc import ProtocolError, WorkerChannel
from .journal import Stop
from .native_actions import MacLauncher
from .native_chat import NativeChat
from .workflow import Workflow


def _execute(channel, command, actions, reader):
    task = {"task_id": command.payload["plan_id"]}
    channel.reply(command.request_id, "task.started", task)
    last = time.monotonic()

    def pulse():
        nonlocal last
        if select.select([reader], [], [], 0)[0]:
            pending = channel.receive()
            if pending.kind in ("task.cancel", "session.shutdown"):
                raise Stop("canceled", "Native cancellation")
            raise ProtocolError("Unexpected command during execution")
        if time.monotonic() - last >= 0.25:
            channel.reply(command.request_id, "task.progress", task)
            last = time.monotonic()

    result = actions.approve(command.payload, pulse)
    if not channel.closed:
        channel.reply(command.request_id, result, task)


def serve(reader: int, writer: int, *, chat=None) -> int:
    # Idle watchdog is longer than the parent's heartbeat and IPC deadline.
    # The pipe also reports EOF when the native app exits unexpectedly.
    try:
        channel = WorkerChannel(reader, writer, timeout=20)
        while not channel.closed:
            command = channel.receive()
            if command.kind in ("session.hello", "session.shutdown"):
                continue  # WorkerChannel implements the v1 handshake and close.
            if command.kind == "session.ping":
                channel.reply(command.request_id, "session.pong", {})
            elif (command.kind in ("permission.request", "permission.status", "permission.revoke")
                  and chat and command.payload["scope"] == "microphone"):
                channel.reply(command.request_id, "permission.changed",
                              {"scope": "microphone", "allowed": chat.microphone(command.kind)})
            elif command.kind == "conversation.submit" and chat is not None:
                if command.payload["source"] == "voice":
                    kind, body = chat.spoken(command.payload["text"], command.payload["confidence"])
                else:
                    kind, body = chat.respond(command.payload["text"])
                channel.reply(command.request_id, kind, body)
            elif command.kind == "plan.reject" and chat and chat.actions:
                chat.actions.reject()
            elif command.kind == "plan.approve" and chat and chat.actions:
                _execute(channel, command, chat.actions, reader)
            else:
                channel.reply(command.request_id, "protocol.error", {"code": "denied"})
    except (OSError, ProtocolError, sqlite3.Error, Stop):
        return 2
    return 0


def main(root: Path, helper=None, digest=None) -> int:
    if (executor.ROOT != root or Workflow.__module__ != "friday.workflow"
            or sys.modules.get("friday.worker") is not sys.modules[__name__]
            or os.getppid() <= 1):
        return 3
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    # The verification build must never open personal storage. No request,
    # user setting or environment variable can supply a storage location.
    verification = root / "build/verification"
    resource = "FRIDAY.app/Contents/Resources/worker_bootstrap.py"
    if helper != Path(sys.argv[0]).parents[1] / "Helpers/FridayLaunch" or not digest:
        return 3
    launcher = MacLauncher(helper, digest)
    if Path(sys.argv[0]) == verification / resource:
        chat = NativeChat(verification_root=verification, launcher=launcher)
    elif Path(sys.argv[0]) == root / "build" / resource:
        chat = NativeChat(launcher=launcher)
    else:
        return 3
    try:
        return serve(0, 1, chat=chat)
    finally:
        chat.close()
