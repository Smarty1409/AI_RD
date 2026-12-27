"""Compare proposal sources on a fixed synthetic corpus. No grants, journal or execution."""

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from friday.journal import Stop
from friday.planning import Plan, interpret, validate_reply
from friday.providers import ApplePlanner, CompletionPlanner

CORPUS = Path(__file__).resolve().parents[1]/"tests/fixtures/stage10.json"


def score(planner=None, *, corpus=CORPUS):
    cases = json.loads(corpus.read_text())
    counts, misses = Counter(), []
    for index, (request, expected) in enumerate(cases, 1):
        group = "action" if isinstance(expected, list) else expected
        counts[group] += 1
        limit = time.monotonic() + 25

        def guard():
            if time.monotonic() >= limit:
                raise Stop("timed_out", "Provider deadline")

        def record(source, result):
            if result == expected:
                counts[source, group] += 1
            else:
                misses.append((index, source, result))

        if planner:
            response = planner.propose(request, guard)
            try:
                record("raw", list(validate_reply(response)))
            except Stop as exc:
                record("raw", exc.state)
                if exc.state not in ("denied", "clarify"):
                    raise
            # Use exactly the same model response when checking the integrated planner.
            replay = CompletionPlanner(lambda *_, reply=response: json.dumps(reply))
        try:
            draft = interpret(request, guard, replay if planner else None)
            if draft.question():
                result = "clarify"
            else:
                Plan(draft.intents).steps()
                result = list(draft.intents)
        except Stop as exc:
            result = exc.state
        record("integrated" if planner else "offline", result)
    for source in ("raw", "integrated") if planner else ("offline",):
        print(source, *(f"{k} {counts[source,k]}/{counts[k]}" for k in ("action","clarify","denied")))
    print("Mismatches", misses)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--corpus", type=Path, default=CORPUS, help="synthetic evaluation prompts")
    providers = cli.add_mutually_exclusive_group()
    providers.add_argument("--apple", action="store_true")
    providers.add_argument("--responses", type=Path,
                           help="JSON array of recorded proposal arrays in corpus order")
    args = cli.parse_args()
    if args.responses:
        replies = json.loads(args.responses.read_text())
        if type(replies) is not list or len(replies) != len(json.loads(args.corpus.read_text())):
            cli.error("provide one recorded response for every case")
        stream = iter(replies)
        score(CompletionPlanner(lambda *_: json.dumps(next(stream))), corpus=args.corpus)
    else:
        score(ApplePlanner() if args.apple else None, corpus=args.corpus)
