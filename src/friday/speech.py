"""Bounded local Apple speech processes and recognition quality gates."""

import json
import os
import re
import signal
import stat
import subprocess
import wave
from pathlib import Path

from .journal import Stop
from .memory import SENSITIVE

REPEAT = "I couldn't hear that clearly. Please repeat or type the request."
PREFIX = re.compile(r"^hey[ ,]+friday(?:[ ,.!?]+|$)", re.I)
STATUS = {
    b"PERMISSION": "Waiting for macOS microphone access. Ctrl-C cancels.",
    b"LISTENING": "Listening • microphone ON • Ctrl-C to stop",
    b"CLOSED": "Microphone OFF • processing locally",
}


def child(argv, guard, data=b"", *, progress=False):
    """No shell, no inherited credentials. Recheck the task throughout input and output."""
    guard()
    with subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True,
        env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"},
    ) as process:
        seen = 0
        try:
            while True:
                guard()
                try:
                    output, errors = process.communicate(data, timeout=0.05)
                    finished = True
                except subprocess.TimeoutExpired as exc:
                    data = None
                    errors, finished = exc.stderr or b"", False
                # communicate returns cumulative stderr, possibly ending in a partial line.
                if progress:
                    for line in errors[seen:].splitlines(keepends=True):
                        if line.endswith(b"\n"):
                            seen += len(line)
                            if message := STATUS.get(line.strip()):
                                print(message, flush=True)
                if finished:
                    guard()
                    return process.returncode, output
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=1)


def build(helper, guard):
    source = Path(__file__).with_suffix(".swift")
    args = ["/usr/bin/swiftc", "-parse-as-library", source, "-Xlinker", "-sectcreate",
            "-Xlinker", "__TEXT", "-Xlinker", "__info_plist", "-Xlinker",
            source.with_suffix(".plist"), "-o", helper]
    try:
        if not child(args, guard)[0]:
            return
    except OSError:
        pass
    raise Stop("failed", "Speech needs macOS 26+ and compatible Swift command line tools. Try friday chat")


def read_pcm(path):
    """Bound both the container and decoded frames. Never pass file paths to the helper."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if stat.S_ISREG(info.st_mode) and info.st_size <= 512 * 1024:
                with wave.open(stream, "rb") as wav:
                    n = wav.getnframes()
                    if (wav.getnchannels() == 1 and wav.getframerate() == 16000
                            and wav.getsampwidth() == 2 and 0 < n <= 192000):
                        data = wav.readframes(n)
                        if len(data) == 2 * n:
                            return data
    except (OSError, EOFError, ValueError, RuntimeError, wave.Error):
        pass
    raise Stop("denied", "Choose a regular 16 kHz mono PCM16 WAV up to 12 seconds and 512 KiB")


def decode(raw, wake):
    """Accept only a short, confident proposal. This never confirms a plan."""
    try:
        result = json.loads(raw)
        text, scores = result["text"], result["confidence"]
    except (KeyError, TypeError, ValueError, RecursionError):
        raise Stop("failed", "Invalid local speech response") from None
    if (type(text) is not str or len(text) > 400 or not text.isprintable()
            or type(scores) is not list or not scores
            or any(type(x) not in (float, int) or not 0.20 <= x <= 1 for x in scores)
            or sum(scores) / len(scores) < 0.72):
        raise Stop("clarify", REPEAT)
    text = text.strip().replace("’", "'")
    if SENSITIVE.search(text):
        raise Stop("denied", "Please keep sensitive information out of voice commands")
    if wake and not PREFIX.match(text):
        raise Stop("clarify", "Please start with Hey Friday and repeat the command.")
    text = PREFIX.sub("", text).strip(" .!?,")
    text = re.sub(r"\ba[ .]*i(?: underscore |[ .]*)r[ .]*d\b", "AI_RD", text, flags=re.I)
    text = re.sub(r"\bAI_RD\.(?= (?:project|workspace|in|and)\b)", "AI_RD", text, flags=re.I)
    text = re.sub(r"\bv[ .]*s[ .]+code\b", "VS Code", text, flags=re.I)
    if not text:
        raise Stop("clarify", "What would you like me to do?")
    if text.lower() in ("yes", "run", "confirm", "retry", "approve"):
        raise Stop("denied", "Voice cannot confirm or retry actions. Review a fresh plan")
    return text


def spoken_request(text):
    # A common dictation of "in VS Code". Require both registered names and
    # exactly one open action. Never repair a guessed name or drop a clause.
    return re.sub(r"^(open (?:my |the )?AI_RD(?: project| workspace)?) and VS Code$",
                  r"\1 in VS Code", text, flags=re.I)


def recognize(helper, guard, *, pcm, seconds, wake):
    live = pcm is None
    args = [helper, "listen", str(seconds)] if live else [helper, "pcm"]
    code, output = child(args, guard, pcm or b"", progress=live)
    if code == 10:
        raise Stop("failed", "Installed US English speech recognition unavailable. Try friday chat")
    if code == 11:
        raise Stop("denied", "Check macOS microphone access in Privacy & Security")
    if code == 12:
        raise Stop("clarify", REPEAT)
    if code == 14:
        raise Stop("canceled", "Audio input stopped")
    if code:
        raise Stop("failed", "Local speech failed. Check input or use friday chat")
    return decode(output, wake)


def speak(message, speaker, rate, guard):
    # Only fixed responses go to the synthesizer, never transcripts or tool output.
    code, _ = child(["/usr/bin/say", "-v", speaker, "-r", str(rate)], guard, message.encode())
    if code:
        raise Stop("failed", "Speech output unavailable. Check the installed voice or use --silent")
