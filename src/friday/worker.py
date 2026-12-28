"""Native companion process. Stage 14A.3 exposes lifecycle operations only."""

import os
import signal
import sys
from pathlib import Path

from . import executor
from .ipc import ProtocolError, WorkerChannel
from .workflow import Workflow


def serve(reader: int, writer: int) -> int:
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
            else:
                # No permission, conversation or action service is registered.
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
    return serve(0, 1)
