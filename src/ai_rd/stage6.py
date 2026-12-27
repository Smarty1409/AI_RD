"""Fixed NN-001 research protocol. Fit the entire panel before opening test data."""

import csv
import json
import math
import platform
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median, stdev
from time import perf_counter
from typing import Callable

import numpy as np

from .comparison import _score
from .lifecycle import TrainingConfig, train
from .neural import Compact, NN001, Shallow
from .regression import fit
from .training import Column, Pairs, TrainingData, normalize_pairs

# name: domain, function, standard deviation of additive Gaussian noise
LAWS = {
    "linear": (0.0, 4.0, lambda x: 1 + 2*x, 0.20),
    "quadratic": (-1.0, 1.0, np.square, 0.03),
    "sqrt": (0.0, 4.0, np.sqrt, 0.05),
    "sine": (0.0, 2*math.pi, np.sin, 0.07),
    "cubic": (-2.0, 2.0, lambda x: x**3, 0.30),
    "exp": (0.0, 4.0, np.exp, 1.40),
}
CASES = tuple(name + tag for name in LAWS for tag in ("", "_noisy")) + ("noise", "shuffled")
CAPACITY = ("quadratic_noisy", "sine_noisy", "shuffled")
SEEDS = (7, 19, 42, 73, 101)
DATA_SEED = 7319
SIZES = (100, 1000, 10000)
PARTS = ("train", "validation", "test", "extrapolation")


@dataclass(frozen=True)
class Study:
    case: str
    n: int
    data_seed: int = DATA_SEED

    def __post_init__(self):
        if self.case not in CASES or self.n not in SIZES:
            raise ValueError("unsupported study")

    @property
    def law(self):
        name = "sine" if self.case in ("noise", "shuffled") else self.case.removesuffix("_noisy")
        return LAWS[name]


@dataclass(frozen=True)
class Sample:
    rows: Pairs
    truth: Column | None


def sample(study: Study, part: str) -> Sample:
    """Generate exactly one partition with its own input, noise and permutation streams."""
    stream = np.random.SeedSequence([study.data_seed, study.n, PARTS.index(part)])
    inputs, noise, permutation = map(np.random.default_rng, stream.spawn(3))
    lo, hi, fn, sigma = study.law
    count = study.n * (70 if part == "train" else 15) // 100
    u = inputs.random((count, 1))
    x = lo + (hi - lo) * u
    if part == "train":
        x[0, 0], x[1, 0] = lo, hi
    elif part == "extrapolation":
        x = hi + (hi - lo) * (1 - u) / 4
    truth = fn(x)
    if study.case == "noise":
        return Sample(Pairs(x, noise.standard_normal(x.shape)), None)
    if study.case == "shuffled":
        return Sample(Pairs(x, permutation.permutation(truth, axis=0)), None)
    y = truth + noise.normal(0, sigma, x.shape) if study.case.endswith("_noisy") else truth.copy()
    return Sample(Pairs(x, y), truth)


def design():
    """Hold observations fixed for the main panel; vary only data in the sensitivity panel."""
    for n in SIZES:
        for case in CASES:
            yield Study(case, n)
    for case in CAPACITY:
        for offset in range(1, 5):
            yield Study(case, 1000, DATA_SEED + offset)


def configuration(study: Study, seed: int) -> TrainingConfig:
    # Fourteen equal-sized updates per pass at every sample size.
    return TrainingConfig(epochs=180, batch_size=study.n // 20, learning_rate=0.02,
                          patience=25, min_delta=1e-5, initial_seed=seed, shuffle_seed=42)


@dataclass(frozen=True)
class Fitted:
    model: str
    parameters: int
    seconds: float
    predict: Callable[[Column], Column]
    seed: int | None = None
    best_epoch: int | None = None
    epochs: int | None = None
    reason: str = "closed_form"


def _baseline(name: str, rows: Pairs) -> Fitted:
    start = perf_counter()
    if name == "mean":
        mean = float(np.mean(rows.y))
        return Fitted(name, 1, perf_counter() - start, lambda x: np.full_like(x, mean))
    model = fit(name, rows.x[:, 0].tolist(), rows.y[:, 0].tolist())
    elapsed = perf_counter() - start
    return Fitted(name, 3 if name == "quadratic" else 2, elapsed,
                  lambda x: np.array([model.predict(float(v)) for v in x[:, 0]])[:, None])


def _neural(cls, data: TrainingData, config: TrainingConfig) -> Fitted:
    start = perf_counter()
    initial = cls.initialize(config.initial_seed)
    result = train(data, config=config, initial_network=initial)
    elapsed = perf_counter() - start

    def predict(x):
        normalized = result.network.forward(result.x_scaler.transform(x)).output
        return result.y_scaler.inverse(normalized)

    return Fitted(cls.__name__, sum(a.size for a in vars(initial).values()), elapsed,
                  predict, config.initial_seed, result.best_epoch, result.history[-1].epoch,
                  result.stop_reason)


def metrics(model: Fitted, observations: Sample, prefix: str) -> dict:
    """Calculate errors in original target units, including clean signal error if defined."""
    predicted = model.predict(observations.rows.x)[:, 0]
    scores = _score(observations.rows.y[:, 0].tolist(), predicted.tolist())
    out = {f"{prefix}_{k}": v for k, v in asdict(scores).items()}
    truth = observations.truth
    out[prefix + "_signal_rmse"] = (
        None if truth is None else float(np.sqrt(np.mean((predicted - truth[:, 0])**2)))
    )
    return out


@dataclass(frozen=True)
class Panel:
    study: Study
    fits: tuple[Fitted, ...]
    reference: str
    development: tuple[dict, ...]
    failures: tuple[dict, ...]


def develop(study: Study) -> Panel:
    """No test generator calls. Baseline choice is frozen by validation RMSE."""
    training, validation = sample(study, "train"), sample(study, "validation")
    data = normalize_pairs(training.rows, validation.rows)
    families = ["mean", "linear", "quadratic"]
    if study.law[0] >= 0:
        families.append("square-root")
    fits = [_baseline(name, training.rows) for name in families]
    architectures = [NN001]
    seeds = SEEDS if study.data_seed == DATA_SEED else (42,)
    if study.data_seed == DATA_SEED and study.case in CAPACITY:
        architectures.extend((Shallow, Compact))
    failures = []
    for cls in architectures:
        for seed in seeds:
            try:
                fits.append(_neural(cls, data, configuration(study, seed)))
            except (ValueError, ArithmeticError) as exc:
                failures.append(dict(**asdict(study), model=cls.__name__, seed=seed, error=str(exc)))

    development = []
    for model in fits:
        scores = metrics(model, training, "train") | metrics(model, validation, "validation")
        scores["validation_gap"] = scores["validation_rmse"] - scores["train_rmse"]
        development.append(scores)
    selected = min(range(len(families)), key=lambda i: development[i]["validation_rmse"])
    return Panel(study, tuple(fits), fits[selected].model, tuple(development), tuple(failures))


def evaluate(panel: Panel) -> list[dict]:
    """Report every frozen fit. No fitting or reranking on evaluation samples."""
    inside = sample(panel.study, "test")
    outside = sample(panel.study, "extrapolation")
    results = []
    for model, dev in zip(panel.fits, panel.development, strict=True):
        row = dict(**asdict(panel.study), model=model.model, seed=model.seed,
                   parameters=model.parameters, fit_seconds=model.seconds,
                   best_epoch=model.best_epoch, epochs=model.epochs, stop_reason=model.reason,
                   reference=panel.reference, **dev)
        row.update(metrics(model, inside, "test"))
        row.update(metrics(model, outside, "extrapolation"))
        row["test_gap"] = row["test_rmse"] - row["train_rmse"]
        results.append(row)
    return results


def summarize(rows: list[dict]) -> list[dict]:
    """Aggregate initializations only. The data-seed sensitivity runs stay separate."""
    baselines = {}
    groups = defaultdict(list)
    for row in rows:
        if int(row["data_seed"]) != DATA_SEED:
            continue
        key = row["case"], row["n"], row["model"]
        if row["stop_reason"] == "closed_form":
            baselines[key] = row
        else:
            groups[key].append(row)

    summaries = []
    for (case, n, model), runs in groups.items():
        first = runs[0]
        ref = baselines[case, n, first["reference"]]
        item = dict(case=case, n=n, model=model, parameters=first["parameters"], runs=len(runs))
        for metric in (
            "fit_seconds", "best_epoch", "train_rmse", "validation_rmse", "test_rmse",
            "test_mae", "test_r2", "validation_gap", "test_gap", "extrapolation_rmse",
            "test_signal_rmse",
        ):
            values = [float(r[metric]) for r in runs if r[metric] not in ("", None)]
            item[metric] = median(values) if values else None
        errors = [float(r["test_rmse"]) for r in runs]
        item.update(
            test_rmse_min=min(errors), test_rmse_max=max(errors),
            test_rmse_sd=stdev(errors) if len(errors) > 1 else None,
            reference=ref["model"], reference_test_rmse=float(ref["test_rmse"]),
            reference_extra_rmse=float(ref["extrapolation_rmse"]),
        )
        for name in ("mean", "linear", "quadratic", "square-root"):
            baseline = baselines.get((case, n, name))
            item[name + "_test_rmse"] = float(baseline["test_rmse"]) if baseline else None
        item["wins"] = sum(error < item["reference_test_rmse"] for error in errors)
        summaries.append(item)
    return summaries


def write_summary(destination: Path, rows: list[dict]) -> None:
    summaries = summarize(rows)
    if not summaries:
        return
    with destination.open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(summaries[0]), lineterminator="\n")
        writer.writeheader()
        for row in summaries:
            writer.writerow({k: format(v, ".8g") if isinstance(v, float) else v
                             for k, v in row.items()})


def run(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    plan = list(design())
    manifest = dict(python=platform.python_version(), numpy=np.__version__,
                    machine=platform.machine(), studies=[asdict(s) for s in plan],
                    primary_data_seed=DATA_SEED, capacity_cases=CAPACITY,
                    configs={n: [asdict(configuration(Study("linear", n), s)) for s in SEEDS]
                             for n in SIZES})
    (destination / "protocol.json").write_text(json.dumps(manifest, indent=2))
    panels = []
    for i, study in enumerate(plan, 1):
        panel = develop(study)
        panels.append(panel)
        print(f"{i}/{len(plan)} {study}: {len(panel.fits)} fits, "
              f"{len(panel.failures)} failures", flush=True)

    failures = [f for p in panels for f in p.failures]
    (destination / "failures.json").write_text(json.dumps(failures, indent=2))
    frozen = [dict(**asdict(p.study), reference=p.reference, model=f.model, seed=f.seed,
                   best_epoch=f.best_epoch, **scores) for p in panels
              for f, scores in zip(p.fits, p.development, strict=True)]
    (destination / "development.json").write_text(json.dumps(frozen, allow_nan=False))
    print("All fits frozen. Opening independent evaluation streams.", flush=True)
    rows = [row for panel in panels for row in evaluate(panel)]
    with (destination / "results.csv").open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    write_summary(destination / "summary.csv", rows)
    print(f"{len(rows)} evaluated; {len(failures)} failed")


if __name__ == "__main__":
    run(Path("artifacts/nn-001-stage6"))
