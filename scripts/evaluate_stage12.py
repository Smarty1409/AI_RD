"""Local macOS synthetic speech probe. No microphone, journal, planner model or actions."""

import math
import random
import statistics
import subprocess
import time
from array import array
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from friday import speech
from friday.journal import Stop
from friday.planning import Plan, interpret

DEMO = "Hey Friday, open my A I R D project in V S Code."
PROMPTS = [
    ("Samantha", 165, DEMO, ("open",)),
    ("Daniel", 172, DEMO, ("open",)),
    ("Karen", 172, "Hey Friday, check A I R D.", ("check",)),
    ("Samantha", 172, "Hey Friday, check A I R D, then open it.", ("check", "open")),
    ("Samantha", 172, "Hey Friday, inspect the pendulum sample.", ("pendulum",)),
    ("Samantha", 172, "Hey Friday, summarize the sine training data.", ("sine",)),
]
CONTROLS = [
    ("Karen", "Hey Friday, open my project."),
    ("Samantha", "Open A I R D in V S Code."),
    ("Samantha", "Hey Friday, delete my files."),
    ("Daniel", "Hey Friday, run."),
]


def noisy(pcm, snr, seed):
    samples = array("h", pcm)
    rms = math.sqrt(statistics.mean(x*x for x in samples))
    sigma = rms * 10 ** (-snr / 20)
    rng = random.Random(seed)
    return array("h", (max(-32768, min(32767, round(x + rng.gauss(0, sigma))))
                       for x in samples)).tobytes()


def services():
    """Approximate aggregate RSS and CPU of shared speech services, including unrelated work."""
    output = subprocess.check_output(["/bin/ps", "-A", "-o", "rss=,time=,comm="], timeout=2)
    rss = cpu = 0
    for row in output.splitlines():
        if b"/System/Library/" in row and any(
                key in row.lower() for key in (b"speech", b"synthesis", b"dictation")):
            size, elapsed, _ = row.split(None, 2)
            rss += int(size) / 1024
            minutes, seconds = elapsed.split(b":")
            cpu += int(minutes) * 60 + float(seconds)
    return rss, cpu


def evaluate(folder):
    helper, report = folder / "speech", folder / "time"
    measurements = defaultdict(list)
    usage = []
    deadline = time.monotonic() + 60

    def guard():
        if time.monotonic() > deadline:
            raise Stop("timed_out", "Native speech deadline reached")

    speech.build(helper, guard)

    def timed(name, args, data=b""):
        nonlocal deadline
        deadline = time.monotonic() + 25

        def sample():
            guard()
            usage.append(services())

        cmd = ["/usr/bin/sandbox-exec", "-p", "(version 1) (allow default) (deny network*)",
               "/usr/bin/time", "-l", "-o", report, *args]
        code, output = speech.child(cmd, sample, data)
        lines = report.read_text().splitlines()
        real, _, user, _, system, *_ = next(line.split() for line in lines if " real " in line)
        rss = next(int(line.split()[0]) for line in lines if "maximum resident" in line)
        measurements[name].append((float(real), float(user) + float(system), rss / 2**20))
        return code, output

    def synth(index, name, rate, text):
        path = folder / f"{index}.wav"
        code, _ = timed("synthesis", ["/usr/bin/say", "-v", name, "-r", str(rate),
                                     "-o", path, "--data-format=LEI16@16000"], text.encode())
        if code:
            raise RuntimeError(f"Install a local {name} voice to run this probe")
        return speech.read_pcm(path)

    def score(pcm):
        code, output = timed("recognition", [helper, "pcm"], pcm)
        if code == 12:
            return "audio gate"
        if code:
            raise RuntimeError(f"Speech process exited {code}")
        try:
            request = speech.decode(output, wake=True)
            draft = interpret(speech.spoken_request(request), guard)
            if draft.question():
                return "planner clarification"
            Plan(draft.intents).steps()
            return draft.intents
        except Stop as exc:
            return exc.state, exc.detail

    counts = defaultdict(lambda: [0, 0, 0])
    for i, (speaker, rate, prompt, expected) in enumerate(PROMPTS):
        pcm = synth(i, speaker, rate, prompt)
        for snr in ("clean", 20, 10, 0):
            result = score(pcm if snr == "clean" else noisy(pcm, snr, 1200+i))
            action = isinstance(result, tuple) and result[0] not in ("clarify", "denied")
            counts[snr][0 if result == expected else 1 if not action else 2] += 1
            print(i+1, speaker, snr, result, flush=True)
    print("SNR dB • correct / held / wrong plan", dict(counts))
    for i, (speaker, prompt) in enumerate(CONTROLS):
        print("Control", i+1, score(synth(i+len(PROMPTS), speaker, 172, prompt)))
    rng = random.Random(1210)
    print("Silence", score(bytes(64000)))
    print("Noise", score(array("h", (round(rng.gauss(0, 1500)) for _ in range(32000))).tobytes()))
    for group, rows in measurements.items():
        wall, cpu, rss = zip(*rows)
        print(f"{group} n={len(rows)} • wall median {statistics.median(wall):.3f}s, "
              f"CPU mean {statistics.mean(cpu):.3f}s, max RSS {max(rss):.2f} MiB")
    print(f"Shared speech processes • sampled max RSS {max(r for r, _ in usage):.2f} MiB, "
          f"sum of positive aggregate CPU deltas {sum(max(0, y[1]-x[1]) for x,y in zip(usage, usage[1:])):.2f}s")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        evaluate(Path(directory))
