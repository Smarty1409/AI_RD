"""FRIDAY comparative study. Development and final evaluation are separate phases."""

import hashlib
import json
import platform
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter

import numpy as np

from .comparison import _score
from .lifecycle import train
from .neural import NN001
from .regression import Model, fit
from .stage6 import LAWS, SIZES, Study, configuration, sample
from .training import Pairs, Standardizer, normalize_pairs

ROOT = Path("artifacts/friday-stage7")
REPLICATES = tuple(range(1, 13))
FUNCTIONS = (*LAWS, "noise", "shuffled")
POLICIES = ("validation", "economy", "simple")
TOLERANCE = 1e-12
COST_BAND = 0.02
SIZE_BAND = 0.01
BOOTSTRAPS = 10_000
BOOTSTRAP_SEED = 907


@dataclass(frozen=True)
class Trial:
    law: str
    n: int
    level: int
    replicate: int

    @property
    def source(self) -> Study:
        # Paired X and Gaussian draws across noise levels. Independent streams
        # across laws, sizes, partitions and replication IDs. No Stage 6 seeds.
        seed = 770000 + 100 * FUNCTIONS.index(self.law) + self.replicate
        suffix = "_noisy" if self.law in LAWS and self.level else ""
        return Study(self.law + suffix, self.n, seed)

    @property
    def models(self) -> tuple[str, ...]:
        roots = ("square-root",) if self.source.law[0] >= 0 else ()
        return ("mean", "linear", *roots, "quadratic", "NN001")


def design():
    for n in SIZES:
        for law in FUNCTIONS:
            levels = (0, 1, 3) if law in LAWS else (int(law == "noise"),)
            for level in levels:
                for replicate in REPLICATES:
                    yield Trial(law, n, level, replicate)


def observations(trial: Trial, part: str) -> Pairs:
    draw = sample(trial.source, part)
    if trial.level == 3:
        return Pairs(draw.rows.x, draw.truth + 3 * (draw.rows.y - draw.truth))
    return draw.rows


def select(validation: dict[str, float], parameters: dict[str, int], scale: float) -> dict:
    """Use validation and training scale only. Cost tier is independent of wall time."""
    if not validation or not all(np.isfinite(v) and v >= 0 for v in validation.values()):
        raise ValueError("invalid validation errors")
    eps = TOLERANCE * scale

    def best(names):
        cutoff = min(validation[name] for name in names) + eps
        tied = [name for name in names if validation[name] <= cutoff]
        return min(tied, key=lambda name: (parameters[name], name))

    simple = [name for name in validation if name != "NN001"]
    winner = best(validation)
    minimum = min(validation.values())
    cheap = [name for name in simple if validation[name] <= minimum * (1 + COST_BAND) + eps]
    economy = winner
    if cheap:
        cutoff = min(validation[name] for name in cheap) * (1 + SIZE_BAND) + eps
        near = [name for name in cheap if validation[name] <= cutoff]
        economy = min(near, key=lambda name: (parameters[name], validation[name], name))
    return {"validation": winner, "economy": economy, "simple": best(simple) if simple else None}


def _fit(name: str, training: Pairs, validation: Pairs, trial: Trial) -> dict:
    start = perf_counter()
    if name == "NN001":
        data = normalize_pairs(training, validation)
        result = train(data, config=configuration(trial.source, 42))
        seconds = perf_counter() - start
        weights = vars(result.network)
        return dict(parameters=sum(w.size for w in weights.values()), fit_seconds=seconds,
                    best_epoch=result.best_epoch, epochs=result.history[-1].epoch,
                    stop_reason=result.stop_reason,
                    state=dict(weights={k: a.tolist() for k, a in weights.items()},
                               x=asdict(result.x_scaler), y=asdict(result.y_scaler)))
    if name == "mean":
        state = {"mean": float(np.mean(training.y))}
    else:
        state = asdict(fit(name, training.x[:, 0].tolist(), training.y[:, 0].tolist()))
    return dict(parameters={"mean": 1, "quadratic": 3}.get(name, 2),
                fit_seconds=perf_counter() - start, state=state)


def _metrics(name: str, state: dict, data: Pairs, prefix: str) -> dict:
    if name == "NN001":
        net = NN001(**{k: np.asarray(a, dtype=np.float64) for k, a in state["weights"].items()})
        z = Standardizer(**state["x"]).transform(data.x)
        predicted = Standardizer(**state["y"]).inverse(net.forward(z).output)[:, 0].tolist()
    elif name == "mean":
        predicted = [state["mean"]] * len(data.x)
    else:
        model = Model(**state)
        predicted = [model.predict(v) for v in data.x[:, 0].tolist()]
    scores = _score(data.y[:, 0].tolist(), predicted)
    return {prefix + "_" + k: v for k, v in asdict(scores).items()}


def develop(trial: Trial) -> dict:
    training = observations(trial, "train")
    validation = observations(trial, "validation")
    scale = float(np.std(training.y))
    models, errors = {}, {}
    for name in trial.models:
        try:
            model = _fit(name, training, validation, trial)
            model.update(_metrics(name, model["state"], training, "train"))
            model.update(_metrics(name, model["state"], validation, "validation"))
            models[name] = model
        except (ValueError, ArithmeticError) as exc:
            errors[name] = str(exc)
    choices = select({k: v["validation_rmse"] for k, v in models.items()},
                     {k: v["parameters"] for k, v in models.items()}, scale)
    return dict(trial=asdict(trial), data_seed=trial.source.data_seed, scale=scale,
                choices=choices, models=models, errors=errors)


def _digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def freeze(folder: Path = ROOT) -> None:
    """Produce a fresh, complete, independently scorable development ledger."""
    folder.mkdir(parents=True, exist_ok=False)
    plan = list(design())
    protocol = dict(
        trials=[asdict(t) for t in plan],
        config={str(n): asdict(configuration(Study("linear", n), 42)) for n in SIZES},
        policy=dict(tolerance=TOLERANCE, cost_band=COST_BAND, size_band=SIZE_BAND),
        bootstrap=dict(seed=BOOTSTRAP_SEED, samples=BOOTSTRAPS),
        python=platform.python_version(), numpy=np.__version__, machine=platform.machine(),
    )
    (folder / "plan.json").write_text(json.dumps(protocol, indent=2))
    ledger = folder / "development.jsonl"
    with ledger.open("x") as stream:
        for i, trial in enumerate(plan, 1):
            record = develop(trial)
            print(json.dumps(record, allow_nan=False), file=stream, flush=True)
            if i % len(REPLICATES) == 0 or record["errors"]:
                print(f"Development {i}/{len(plan)} {trial} {record['errors']}", flush=True)
    (folder / "frozen.sha256").write_text(_digest(ledger))
    print("Development frozen. No final evaluation data generated.")


if __name__ == "__main__":
    freeze()
