"""Explicit local memory controls. Only the user interface can request an edit."""

import argparse
import json
import re
from dataclasses import asdict
from datetime import datetime, timezone

from .journal import Stop
from .memory import Memory


class _MemoryParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally quotes the invalid value, which might be sensitive.
        super().error("Invalid memory command. See friday memory --help")


def add_commands(commands):
    root = commands.add_parser("memory", help="manage private personal memory",
        description="Use preference sample (sine or pendulum), project (AI_RD), editor (vscode), "
                    "app or project aliases, or workflow aliases (check,open,pendulum,sine). "
                    "Never supply secrets.")
    actions = root.add_subparsers(dest="operation", required=True, parser_class=_MemoryParser)
    listing = actions.add_parser("list", help="inspect all current facts and observed task history")
    search = actions.add_parser("search", help="rank confirmed and observed matches")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5)
    add = actions.add_parser("add", help="add a fact, registration or ordered workflow")
    add.add_argument("kind", choices=("preference", "app", "project", "workflow"))
    add.add_argument("name", help="preference field or short personal alias")
    correct = actions.add_parser("correct", help="replace one current fact by revision")
    correct.add_argument("--name", help="new alias for an application, project or workflow")
    forget = actions.add_parser("forget", help="remove one current record by revision")
    for command in (correct, forget):
        command.add_argument("revision", type=int)
    for command in (add, correct):
        command.add_argument("value", help="catalog identifier or comma-separated workflow")
        command.add_argument("--uncertain", action="store_true", help="retain for review only")
        command.add_argument("--days", type=int, help="expiry in days (1 to 3650)")
    for command in (listing, search, add, correct, forget):
        command.add_argument("--json", action="store_true")


def display(records):
    if not records:
        print("No matching memories.")
    for r in records:
        expiry = datetime.fromtimestamp(r.expires, timezone.utc).isoformat() if r.expires else "none"
        label = f"{r.value} ({r.uses} verified)" if r.kind == "history" else f"{r.name} = {r.value}"
        print(f"#{r.revision}  {r.kind}  {label}  [{r.state}, expiry {expiry}]")


def run(args, journal):
    store = Memory(journal)
    if args.operation == "forget":
        store.forget(args.revision)
        print(json.dumps({"forgotten": args.revision}) if args.json else "Memory forgotten.")
        return
    if args.operation == "list":
        records = store.inventory()
    elif args.operation == "search":
        records = store.search(args.query, limit=args.limit)
    else:
        item = store.save(getattr(args, "kind", None), args.name, args.value,
                          revision=getattr(args, "revision", None),
                          rename=args.name if args.operation == "correct" else None,
                          uncertain=args.uncertain, days=args.days)
        records = [item]
    if args.json:
        print(json.dumps([asdict(r) for r in records]))
    else:
        display(records)


def chat_command(flow, response):
    """Explicit user turns only. No generated content enters this interface."""
    store = Memory(flow.log)
    text = response.rstrip("?.!")
    if text in ("what do you remember", "show memory", "show task history"):
        records = store.inventory()
        if text == "show task history":
            records = [r for r in records if r.kind == "history"]
        elif sample := flow.context.temporary():
            print(f"Session only • sample = {sample}")
        display(records)
        return True
    if text.startswith(("remember ", "forget ", "use ")) or text == "clear session preference":
        match = re.fullmatch(r"remember (?:that )?my preferred sample is (pendulum|sine)", text)
        temporary = re.fullmatch(r"use (pendulum|sine) for this session", text)
        if text.startswith("use ") and not temporary:
            return False
        flow.discard()
        if match:
            display([store.save("preference", "sample", match[1])])
        elif temporary or text == "clear session preference":
            flow.context.set_sample(temporary[1] if temporary else None)
            print("Updated the session preference. Persistent facts are unchanged.")
        else:
            raise Stop("denied", "Use friday memory to manage structured facts. Do not enter secrets")
        return True
    return False
