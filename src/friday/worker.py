"""Native companion process. Only lifecycle messages and offline text previews."""

import os
import signal
import sys
from pathlib import Path

from . import executor
from .ipc import ProtocolError, WorkerChannel
from .native_chat import NativeChat
from .workflow import Workflow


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
            elif (command.kind == "conversation.submit" and chat is not None
                  and command.payload["source"] == "text"):
                kind, body = chat.respond(command.payload["text"])
                channel.reply(command.request_id, kind, body)
            else:
                channel.reply(command.request_id, "protocol.error", {"code": "denied"})
    except (OSError, ProtocolError):
        return 2
    return 0


def main(root: Path) -> int:
    if (executor.ROOT != root or Workflow.__module__ != "friday.workflow"
            or sys.modules.get("friday.worker") is not sys.modules[__name__]
            or os.getppid() <= 1):
        return 3
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    # The verification build must never open personal storage. No request,
    # user setting or environment variable can supply a storage location.
    verification = root / "build/verification"
    resource = "FRIDAY.app/Contents/Resources/worker_bootstrap.py"
    if Path(sys.argv[0]) == verification / resource:
        chat = NativeChat(verification_root=verification)
    elif Path(sys.argv[0]) == root / "build" / resource:
        chat = NativeChat()
    else:
        return 3
    try:
        return serve(0, 1, chat=chat)
    finally:
        chat.close()
