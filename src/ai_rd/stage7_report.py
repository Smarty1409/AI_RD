"""Final scoring and paired summaries for FRIDAY. No training or tuning here."""

import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from .stage7 import (BOOTSTRAPS, BOOTSTRAP_SEED, POLICIES, REPLICATES, ROOT, TOLERANCE,
                     Trial, _digest, _metrics, design, observations)

REGIMES = ("test", "extrapolation")
METRICS = ("fit_seconds", "validation_gap", "test_gap", "extrapolation_gap") + tuple(
    f"{part}_{measure}" for part in ("train", "validation", *REGIMES)
    for measure in ("mae", "rmse", "r2")
)


def frozen_runs(folder: Path) -> list[dict]:
    path = folder / "development.jsonl"
    if (folder / "frozen.sha256").read_text().strip() != _digest(path):
        raise ValueError("development ledger changed after freeze")
    plan = json.loads((folder / "plan.json").read_text())
    with path.open() as stream:
        runs = [json.loads(line) for line in stream]
    expected = [Trial(**t) for t in plan["trials"]]
    if expected != list(design()) or [Trial(**r["trial"]) for r in runs] != expected:
        raise ValueError("incomplete or changed experiment panel")
    for trial, run in zip(expected, runs, strict=True):
        if set(run["models"]) | set(run["errors"]) != set(trial.models):
            raise ValueError("missing candidate in development ledger")
        if any(run["choices"][p] not in run["models"] for p in POLICIES):
            raise ValueError("invalid frozen choice")
    return runs


def score(run: dict) -> tuple[list[dict], list[dict]]:
    """Score all locked candidates. The hindsight minimum measures regret only."""
    trial = Trial(**run["trial"])
    samples = {part: observations(trial, part) for part in REGIMES}
    keys = dict(**run["trial"], data_seed=run["data_seed"])
    candidates = {}
    for name, fitted in run["models"].items():
        row = dict(**keys, model=name, parameters=fitted["parameters"],
                   fit_seconds=fitted["fit_seconds"], epochs=fitted.get("epochs"),
                   best_epoch=fitted.get("best_epoch"),
                   stop_reason=fitted.get("stop_reason", "closed_form"))
        for part in ("train", "validation"):
            for metric in ("mae", "rmse", "r2"):
                row[f"{part}_{metric}"] = fitted[f"{part}_{metric}"]
        for part, sample in samples.items():
            row.update(_metrics(name, fitted["state"], sample, part))
        for part in ("validation", *REGIMES):
            row[part + "_gap"] = row[part + "_rmse"] - row["train_rmse"]
        candidates[name] = row

    decisions = []
    for regime in REGIMES:
        metric = regime + "_rmse"
        minimum = min(r[metric] for r in candidates.values())
        eps = TOLERANCE * run["scale"]
        for policy in POLICIES:
            choice = run["choices"][policy]
            selected = candidates[choice]
            loss = selected[metric]
            decisions.append(dict(
                **keys, regime=regime, policy=policy, choice=choice, rmse=loss,
                hindsight_rmse=minimum, exact=int(loss <= minimum + eps),
                within_2pct=int(loss <= minimum * 1.02 + eps),
                regret=max(0.0, loss - minimum),
                normalized_regret=max(0.0, loss - minimum) / run["scale"],
                parameters=selected["parameters"], fit_seconds=selected["fit_seconds"],
                neural=int(choice == "NN001"),
            ))
    return list(candidates.values()), decisions


def stats(values, indices) -> dict:
    """Pointwise percentile interval for a mean across independent data draws."""
    a = np.asarray(values, dtype=np.float64)
    if a.ndim != 1 or not np.isfinite(a).all() or a.size != indices.shape[1]:
        raise ValueError("invalid replicate vector")
    means = a[indices].mean(axis=1)
    lo, hi = np.quantile(means, [0.025, 0.975])
    return dict(mean=float(a.mean()), median=float(np.median(a)),
                sd=float(a.std(ddof=1)), lo95=float(lo), hi95=float(hi))


def groups(rows, *fields):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[k] for k in fields)].append(row)
    for key, values in result.items():
        yield dict(zip(fields, key, strict=True)), sorted(values, key=lambda r: r["replicate"])


def summaries(models, decisions):
    draws = np.random.default_rng(BOOTSTRAP_SEED)
    samples = {}

    def resample(values):
        n = len(values)
        if n < 2:
            raise ValueError("fewer than two replications for an interval")
        if n not in samples:
            samples[n] = draws.integers(0, n, (BOOTSTRAPS, n))
        return stats(values, samples[n])

    result = []
    for keys, rows in groups(models, "law", "n", "level", "model"):
        for metric in METRICS:
            values = [r[metric] for r in rows if r[metric] is not None]
            result.append(dict(**keys, parameters=rows[0]["parameters"], count=len(values),
                               metric=metric, **resample(values)))

    # Pair each NN loss with the baseline selected *on validation* for this same draw.
    lookup = {(r["law"], r["n"], r["level"], r["replicate"]): r
              for r in models if r["model"] == "NN001"}
    comparisons = []
    for keys, rows in groups([r for r in decisions if r["policy"] == "simple"],
                             "law", "n", "level", "regime"):
        differences = []
        for row in rows:
            nn = lookup.get((row["law"], row["n"], row["level"], row["replicate"]))
            if nn is not None:
                differences.append(row["rmse"] - nn[row["regime"] + "_rmse"])
        comparisons.append(dict(**keys, count=len(differences),
                                neural_wins=sum(v > 0 for v in differences),
                                **resample(differences)))

    # Related noise levels share draws. Resample whole replication-ID blocks
    # after averaging equally over design cells, never individual fits or rows.
    reliability = []
    for keys, rows in groups(decisions, "regime", "policy"):
        blocks = [block for _, block in groups(rows, "replicate")]
        if len(blocks) != len(REPLICATES) or len({len(b) for b in blocks}) != 1:
            raise ValueError("incomplete replication blocks")
        for metric in ("exact", "within_2pct", "normalized_regret", "neural",
                       "parameters", "fit_seconds"):
            values = [np.mean([r[metric] for r in block]) for block in blocks]
            reliability.append(dict(**keys, metric=metric, trials=len(rows),
                                    blocks=len(blocks), **resample(values)))
    return result, comparisons, reliability


def write_csv(path: Path, records: list[dict]):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def evaluate(folder: Path = ROOT) -> None:
    runs = frozen_runs(folder)
    models, decisions, failures = [], [], []
    for run in runs:
        results, choices = score(run)
        models.extend(results)
        decisions.extend(choices)
        failures.extend(dict(**run["trial"], model=k, reason=v) for k, v in run["errors"].items())
    with (folder / "failures.json").open("x") as f:
        json.dump(failures, f, indent=2)
    write_csv(folder / "models.csv", models)
    write_csv(folder / "decisions.csv", decisions)
    metrics, differences, policies = summaries(models, decisions)
    write_csv(folder / "statistics.csv", metrics)
    write_csv(folder / "paired.csv", differences)
    write_csv(folder / "policies.csv", policies)
    print(f"FRIDAY: {len(runs)} datasets, {len(models)} scored fits, {len(failures)} failures")


if __name__ == "__main__":
    evaluate()
