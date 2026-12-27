"""One user-initiated utterance at a time, with independent keyboard approval."""

import sys
import termios
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import executor, speech
from .conversation import describe
from .journal import Stop
from .planning import UNSUPPORTED
from .workflow import Preview

ACTIONS = {
    "check": "check the workspace",
    "open": "open A I R D in V S Code",
    "pendulum": "summarize the pendulum sample",
    "sine": "summarize the sine sample",
}


@contextmanager
def phase(flow, name, *, microphone=None):
    """Use the same authenticated, cancellable execution slot as text plans."""
    task = uuid4().hex
    log = flow.log
    with flow._active(task) as check:
        with log.db:
            log.log(task, "voice", name)
        def guard():
            check()
            if microphone is not None:
                if not microphone or microphone[0] != executor.workspace_identity():
                    raise Stop("denied", "Microphone off. Review 'friday grant --microphone' first")
                if not sys.stdin.isatty() or log.microphone_permission() != microphone:
                    raise Stop("revoked", "Terminal or microphone grant changed. Recording discarded")

        guard()
        yield guard
        with log.db:
            log.db.execute("BEGIN IMMEDIATE")
            guard()
            log.finish(task, "completed", name)


def hear(args, flow, helper):
    live = args.file is None
    if live and not sys.stdin.isatty():
        raise Stop("denied", "Listening requires a keypress in a terminal")
    # A failed second take must not leave an earlier plan available for confirmation.
    if flow.pending or flow.remaining:
        flow.discard()
    # Bind authorization to the keypress, even if the compiler takes several seconds.
    # An empty tuple is a denied recording. None identifies a file-only request.
    grant = (flow.log.microphone_permission() or ()) if live else None
    if not helper.exists():
        with phase(flow, "Prepare local speech", microphone=grant) as guard:
            speech.build(helper, guard)
    try:
        with phase(flow, "Microphone command" if live else "Recorded command",
                   microphone=grant) as guard:
            pcm = None if live else speech.read_pcm(args.file)
            if live:
                print(f"Starting a single {args.seconds} second take. Ctrl-C to stop.", flush=True)
            return speech.recognize(helper, guard, pcm=pcm, seconds=args.seconds, wake=args.wake)
    finally:
        if live:
            print("Capture ended • microphone OFF", flush=True)


def reply(args, flow, message):
    if args.silent:
        return
    try:
        with phase(flow, "Speak response") as guard:
            speech.speak(message, args.speaker, args.rate, guard)
    except Stop as exc:
        print("FRIDAY • Speech output", exc.state, exc.detail)
        if exc.state in ("canceled", "timed_out", "revoked"):
            flow.discard()
        else:
            args.silent = True
            print("Continuing with text replies.")


def preview(args, flow, text):
    result = flow.prepare(text)
    if not isinstance(result, Preview):
        print("FRIDAY •", result)
        reply(args, flow, result.replace("AI_RD", "A I R D"))
        return
    describe(result)
    summary = ("play the latest eligible YouTube video from the channel on screen"
               if result.plan.channel else ", then ".join(ACTIONS[key] for key in result.plan.intents))
    if sys.stdin.isatty() and sys.stdout.isatty():
        print("FRIDAY • Check the transcript and plan. Type run to approve or cancel to discard.")
        reply(args, flow, f"Shall I {summary}? Type run to approve.")
    else:
        print("FRIDAY • Preview only. Approval requires an interactive terminal.")
        reply(args, flow, f"Preview only. I could {summary}.")


def confirm(args, flow):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise Stop("denied", "Approval requires an interactive terminal")
    pending = flow.pending
    results = flow.confirm(keyboard=True)
    print("FRIDAY • Verified all steps.", *results, sep="\n", flush=True)
    message = "All steps verified."
    if pending.plan.intents == ("open",):
        message = "A I R D is open in V S Code."
    elif pending.plan.intents == ("check",):
        message = "The workspace is ready."
    reply(args, flow, message)


def dialog(args, flow, reset):
    if not 110 <= args.rate <= 240:
        raise Stop("denied", "Choose a speech rate from 110 to 240 words per minute")
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if not interactive and args.file is None:
        raise Stop("denied", "Live voice requires an interactive terminal. Use --file for a preview")
    print("FRIDAY • Local English speech. Microphone OFF. No audio saved by FRIDAY.")
    print("Ctrl-C interrupts. Type a correction, cancel or quit. Only typed run can approve.")
    if args.file is None:
        print("Press Enter for one recording. Use friday revoke --microphone to disable access.")
    if args.wake:
        print("Start each spoken request with Hey Friday.")
    first = args.file is not None
    with TemporaryDirectory(dir=flow.log.directory) as folder:
        helper = Path(folder) / "speech"
        try:
            while not reset():
                try:
                    from_file = first
                    first = False
                    if from_file:
                        line = ""
                    else:
                        # Ignore type-ahead from before the review or the end of playback.
                        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
                        line = input("You › ").strip()
                    command = line.lower()
                    if command in ("quit", "exit"):
                        return 0
                    if command in ("cancel", "stop", "no"):
                        flow.discard()
                        print("FRIDAY • Pending work cleared.")
                        continue
                    if command == "run":
                        confirm(args, flow)
                    elif line:
                        preview(args, flow, line)
                    elif args.file is None or from_file:
                        request = hear(args, flow, helper)
                        print("Heard •", request, flush=True)
                        preview(args, flow, speech.spoken_request(request))
                    else:
                        print("File mode. Type a correction or quit to choose another recording.")
                    if not interactive:
                        return 0
                except Stop as exc:
                    print("FRIDAY •", exc.state, exc.detail)
                    if exc.state == "clarify" or exc.detail == UNSUPPORTED:
                        reply(args, flow, "Could you repeat or clarify that request?")
                    elif exc.state == "unknown":
                        reply(args, flow, "I couldn't verify the result. Please check the screen.")
                    elif exc.state in ("failed", "denied"):
                        reply(args, flow, "I couldn't complete that request. Please check the screen.")
                    if not interactive:
                        return {"timed_out": 124, "canceled": 130}.get(exc.state, 1)
            return 130
        except EOFError:
            return 0
        except KeyboardInterrupt:
            return 130
        except termios.error:
            raise Stop("canceled", "Terminal unavailable. Session closed") from None
        finally:
            flow.discard()
