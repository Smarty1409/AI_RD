"""Isolated import check and inert IPC test peer. No personal storage or tool access."""

import importlib
import importlib.util
import os
import stat
import sys
from pathlib import Path


def require(condition, detail):
    if not condition:
        raise SystemExit(f"Isolated startup check failed: {detail}")


def checked(path):
    info = path.lstat()
    require(path == path.resolve() and info.st_uid == os.getuid()
            and not info.st_mode & 0o022 and (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)),
            f"untrusted checkout path {path}")
    return path


def ipc_peer(ipc):
    """Test-only fixture. Never invoke the planner or report successful execution."""
    try:
        channel = ipc.WorkerChannel(0, 1)
        while not channel.closed:
            cmd = channel.receive()
            if cmd.kind in ("session.hello", "session.shutdown", "plan.reject"):
                continue
            if cmd.kind == "session.ping":
                channel.reply(cmd.request_id, "session.pong", {})
            elif cmd.kind == "conversation.submit":
                channel.reply(cmd.request_id, "conversation.clarify", {"text": cmd.payload["text"]})
            else:
                channel.reply(cmd.request_id, "protocol.error", {"code": "denied"})
    except ipc.ProtocolError:
        raise SystemExit(2) from None


def main():
    root = checked(Path(__file__).resolve().parents[1])
    venv = checked(root / ".venv")
    checked(venv / "bin")
    checked(venv / "pyvenv.cfg")
    base = Path("/Library/Frameworks/Python.framework/Versions/3.14")
    executable = Path(sys.executable)
    require(executable == venv / "bin/python" and executable.resolve() == base / "bin/python3.14"
            and Path(sys.prefix) == venv and Path(sys.base_prefix) == base, "interpreter or prefix")
    flags = sys.flags
    require(flags.isolated and flags.safe_path and flags.no_site and flags.no_user_site
            and flags.ignore_environment and flags.dont_write_bytecode, "isolation flags")
    require(sys.path == [str(base / "lib" / path) for path in
                         ("python314.zip", "python3.14", "python3.14/lib-dynload")], "initial module path")
    for package in ("friday", "ai_rd"):
        require(importlib.util.find_spec(package) is None, f"unexpected initial {package} import")

    # -S disables editable .pth discovery. Only accept the exact plain source
    # path from this install. Never execute .pth lines or enable site packages.
    site = checked(checked(checked(venv / "lib") / "python3.14") / "site-packages")
    marker = checked(site / "__editable__.ai_rd-0.2.0.pth")
    source = checked(root / "src")
    require(marker.read_text(encoding="utf-8").splitlines() == [str(source)], "editable path")
    for package in ("friday", "ai_rd"):
        directory = checked(source / package)
        checked(directory / "__init__.py")
        for module in directory.glob("*.py"):
            checked(module)

    sys.path.append(str(source))
    peer = sys.argv[1:] == ["--ipc-peer"]
    modules = ("friday.ipc",) if peer else ("friday.workflow", "friday.journal", "ai_rd.analysis", "friday.ipc")
    for name in modules:
        module = importlib.import_module(name)
        require(Path(module.__file__) == source.joinpath(*name.split(".")).with_suffix(".py"),
                f"unexpected {name} origin")
    require("site" not in sys.modules and sys.path[-1] == str(source), "site initialization")
    if peer:
        return ipc_peer(sys.modules["friday.ipc"])
    print(f"Python {sys.version.split()[0]} • isolated editable-source imports passed (-I -S -B)")


if __name__ == "__main__":
    main()
