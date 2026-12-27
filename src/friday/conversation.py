"""Interactive text turns and non-executing, machine-readable plan previews."""

import json
import sys

from .journal import Stop
from .memory_cli import chat_command
from .planning import OPERATIONS
from .providers import ApplePlanner
from .workflow import Preview, Workflow


def describe(preview):
    print(f"Plan {preview.task} • {preview.source}")
    if preview.plan.channel:
        print(f"  1. Search YouTube for {preview.plan.channel}, verify the channel, and play the "
              "latest eligible upload in a separate Chrome window. This requires internet access.")
        return
    for step, key in zip(preview.plan.steps(), preview.plan.intents, strict=True):
        after = f" (after step {step.depends_on[0]})" if step.depends_on else ""
        print(f"  {step.id}. {OPERATIONS[key][2]}{after}")


def chat(flow, *, reset_interrupt=lambda: None):
    print("FRIDAY • Type help for examples, cancel to clear a plan, or quit.")
    while True:
        if reset_interrupt():
            flow.discard()
            return 130
        try:
            if flow.pending and flow.pending.plan.channel and sys.stdin.isatty():
                import termios
                termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
            text = input("You › " if sys.stdin.isatty() else "").strip()
        except (EOFError, KeyboardInterrupt):
            flow.discard()
            return 0
        if not text:
            continue
        response = text.lower()
        if response in ("quit", "exit"):
            flow.discard()
            return 0
        if response in ("no", "cancel", "stop", "never mind"):
            flow.discard()
            print("FRIDAY • Cleared pending work.")
            continue
        if response in ("help", "what can you do?"):
            print("FRIDAY • Try 'Check AI_RD, then open it' or 'Summarize the pendulum sample'.")
            print("For YouTube, try 'Play the latest YouTube video from @handle'. Review and type run.")
            print("With memory access, try 'What do you remember?' or 'Repeat my last task'.")
            print("Use run to confirm the displayed steps, retry to preview safe remaining work,")
            print("results for the last attempt, or Ctrl-C during an active task to stop it.")
            continue
        if response in ("results", "what did you find?", "what did you find", "show results"):
            print(*(flow.results or ["No verified results in this session."]), sep="\n")
            continue
        try:
            if chat_command(flow, response):
                continue
            if response in ("run", "confirm", "yes"):
                results = flow.confirm(keyboard=response == "run")
                print("FRIDAY • Verified all steps.", *results, sep="\n")
            else:
                reply = flow.prepare(text)
                if isinstance(reply, Preview):
                    describe(reply)
                    print("FRIDAY • Type run to approve this plan or cancel to discard it.")
                else:
                    print("FRIDAY •", reply)
        except Stop as exc:
            print("FRIDAY •", exc.state, exc.detail)
            if response in ("run", "confirm", "yes") and flow.results:
                print("Verified results retained. Type results to review them.")
            if flow.remaining:
                print("Type retry for a new preview of only the unfinished steps.")


def run(args, runner, canceled, reset):
    planning = args.command == "plan"
    flow = Workflow(
        runner, timeout=args.timeout, canceled=canceled,
        model=None if args.planner == "offline" else ApplePlanner(),
        strict=args.planner == "apple",
        started=None if planning else lambda task: print("FRIDAY task", task, flush=True),
    )
    if args.command == "voice":
        from .voice import dialog
        return dialog(args, flow, reset)
    if not planning:
        return chat(flow, reset_interrupt=reset)
    result = flow.prepare(args.request, preview_only=True)
    if isinstance(result, Preview):
        if args.json:
            print(json.dumps(dict(task=result.task, state="preview_only", source=result.source,
                                  steps=result.plan.report()), indent=2))
        else:
            describe(result)
            print("Preview only. Use friday chat to review and run a request.")
    elif args.json:
        print(json.dumps(dict(state="clarify", question=result)))
    else:
        print("FRIDAY •", result)
    return 0
