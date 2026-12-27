"""Offline FRIDAY console for the registered local VS Code action."""

import argparse
import signal
import sqlite3
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(prog="friday", description="FRIDAY • local AI_RD workspace")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("grant", help="authorize the current AI_RD checkout in VS Code")
    commands.add_parser("revoke", help="invalidate permission including active work")
    commands.add_parser("status", help="show local permission and recent UTC audit events")
    cancel = commands.add_parser("cancel", help="request cancellation of the active task")
    cancel.add_argument("task", help="task ID printed by run")
    run = commands.add_parser("run", help="execute a supported offline workspace request")
    run.add_argument("request", help="e.g. 'Open AI_RD in VS Code'")
    run.add_argument("--dry-run", action="store_true", help="validate without opening the editor")
    run.add_argument("--timeout", type=float, default=20, help="total seconds (default 20, maximum 120)")
    args = parser.parse_args()
    if sys.platform != "darwin":
        print("FRIDAY Stage 9 requires macOS", file=sys.stderr)
        return 1

    from .executor import ROOT, Executor, authenticate, workspace_identity
    from .journal import Journal, Stop
    from .vscode import VSCode

    journal = None
    try:
        user = authenticate()
        home = Path(user.pw_dir)
        journal = Journal(home / "Library/Application Support/FRIDAY")
        if args.command == "grant":
            journal.grant(workspace_identity())
            print(f"FRIDAY authorized VS Code for {ROOT}")
        elif args.command == "revoke":
            journal.revoke()
            print("FRIDAY local permission revoked")
        elif args.command == "status":
            events = journal.recent()
            grant = journal.permission()
            valid = grant is not None and grant[0] == workspace_identity()
            print("VS Code • AI_RD permission", "active" if valid else "inactive")
            for at, task, state, detail in events:
                print(at, "UTC", task or "-", state, detail)
        elif args.command == "cancel":
            journal.cancel(args.task)
            print("Cancellation requested. Check status for the final outcome")
        else:
            interrupted = False

            def interrupt(*_):
                nonlocal interrupted
                interrupted = True

            signal.signal(signal.SIGINT, interrupt)
            signal.signal(signal.SIGTERM, interrupt)
            editor = VSCode(home, user.pw_name, journal.directory)
            state, detail = Executor(journal, editor).run(
                args.request, timeout=args.timeout, dry_run=args.dry_run,
                canceled=lambda: interrupted,
                started=lambda task: print("FRIDAY task", task, flush=True),
            )
            print(state, detail)
        return 0
    except Stop as exc:
        if journal is None:
            # Never open another account's journal to record an authentication denial.
            import syslog
            syslog.syslog(syslog.LOG_WARNING, "FRIDAY local executor access denied")
        print("FRIDAY", exc.state, exc.detail, file=sys.stderr)
        return {"canceled": 130, "timed_out": 124}.get(exc.state, 1)
    except (OSError, sqlite3.Error, KeyError):
        print("FRIDAY could not verify the local account or access private task storage", file=sys.stderr)
        return 1
    finally:
        if journal is not None:
            journal.db.close()


if __name__ == "__main__":
    raise SystemExit(main())
