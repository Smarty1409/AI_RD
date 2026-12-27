"""Offline FRIDAY console for the registered local VS Code action."""

import argparse
import signal
import sqlite3
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(prog="friday", description="FRIDAY • local AI_RD workspace")
    commands = parser.add_subparsers(dest="command", required=True)
    grant = commands.add_parser("grant", help="authorize the current AI_RD checkout in VS Code")
    capabilities = grant.add_mutually_exclusive_group()
    capabilities.add_argument("--research", action="store_true", help="grant bundled sample inspection only")
    capabilities.add_argument("--memory", choices=("read", "write"),
                              help="grant memory access only. Write includes verified task history")
    revoke = commands.add_parser("revoke", help="invalidate all local permissions including active work")
    scopes = revoke.add_mutually_exclusive_group()
    scopes.add_argument("--research", action="store_true", help="revoke sample inspection only")
    scopes.add_argument("--memory", action="store_true", help="revoke memory access only")
    if sys.platform == "darwin":
        from . import memory_cli
        memory_cli.add_commands(commands)
    chat = commands.add_parser("chat", help="review and confirm plans in a local text conversation")
    plan = commands.add_parser("plan", help="preview a request without executing it")
    plan.add_argument("request")
    plan.add_argument("--json", action="store_true", help="show structured steps and dependencies")
    for command in (chat, plan):
        command.add_argument("--planner", choices=("auto", "offline", "apple"), default="auto",
                             help="auto with fallback, deterministic offline, or strict Apple")
        command.add_argument("--timeout", type=float, default=20, help="seconds per planning or execution phase")
    commands.add_parser("status", help="show local permission and recent UTC audit events")
    cancel = commands.add_parser("cancel", help="request cancellation of the active task")
    cancel.add_argument("task", help="task ID printed by run")
    run = commands.add_parser("run", help="execute a supported offline workspace request")
    run.add_argument("request", help="e.g. 'Open AI_RD in VS Code'")
    run.add_argument("--dry-run", action="store_true", help="validate without opening the editor")
    run.add_argument("--timeout", type=float, default=20, help="total seconds (default 20, maximum 120)")
    args = parser.parse_args()
    if sys.platform != "darwin":
        print("FRIDAY local execution requires macOS", file=sys.stderr)
        return 1

    from .executor import ROOT, Executor, authenticate, workspace_identity
    from .journal import Journal, Stop
    from .memory import Memory
    from .vscode import VSCode

    journal = None
    try:
        user = authenticate()
        home = Path(user.pw_dir)
        journal = Journal(home / "Library/Application Support/FRIDAY")
        if args.command == "memory":
            memory_cli.run(args, journal)
        elif args.command == "grant" and args.memory:
            Memory(journal).grant(args.memory)
            print("FRIDAY authorized local memory", args.memory)
            if args.memory == "write":
                print("Verified conversation plans will contribute to 30-day local task history.")
        elif args.command == "revoke" and args.memory:
            Memory(journal).revoke()
            print("FRIDAY memory permission revoked")
        elif args.command == "grant" and args.research:
            journal.grant_samples(workspace_identity())
            print("FRIDAY authorized read-only inspection of the bundled pendulum and sine samples")
        elif args.command == "grant":
            journal.grant(workspace_identity())
            print(f"FRIDAY authorized VS Code for {ROOT}")
        elif args.command == "revoke":
            journal.revoke(samples_only=args.research)
            print("FRIDAY sample permission revoked" if args.research else "FRIDAY local permissions revoked")
        elif args.command == "status":
            events = journal.recent()
            grant = journal.permission()
            valid = grant is not None and grant[0] == workspace_identity()
            print("VS Code • AI_RD permission", "active" if valid else "inactive")
            samples = journal.sample_permission()
            valid = samples is not None and samples[0] == workspace_identity()
            print("Research • sample permission", "active" if valid else "inactive")
            access = Memory(journal).access()
            print("Personal memory •", access.mode if access else "inactive")
            for at, task, state, detail in events:
                print(at, "UTC", task or "-", state, detail)
        elif args.command == "cancel":
            journal.cancel(args.task)
            print("Cancellation requested. Check status for the final outcome")
        else:
            interrupted = terminating = False

            def interrupt(signum, frame):
                nonlocal interrupted, terminating
                interrupted = True
                terminating = signum == signal.SIGTERM
                if args.command == "chat":
                    raise KeyboardInterrupt

            def reset():
                nonlocal interrupted
                interrupted = False
                return terminating

            signal.signal(signal.SIGINT, interrupt)
            signal.signal(signal.SIGTERM, interrupt)
            editor = VSCode(home, user.pw_name, journal.directory)
            if args.command in ("chat", "plan"):
                from .conversation import run as converse
                return converse(args, Executor(journal, editor), lambda: interrupted, reset)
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
