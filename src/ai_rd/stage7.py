"""FRIDAY comparative study. Development and final evaluation are separate phases."""

import hashlib
import json
import platform
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .candidates import COST_BAND, POLICIES, SIZE_BAND, TOLERANCE, fit_candidate, predict, select
from .comparison import _score
from .stage6 import LAWS, SIZES, Study, configuration, sample
from .training import Pairs

ROOT = Path("artifacts/friday-stage7")
REPLICATES = tuple(range(1, 13))
FUNCTIONS = (*LAWS, "noise", "shuffled")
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


def _fit(name: str, training: Pairs, validation: Pairs, trial: Trial) -> dict:
    return fit_candidate(name, training, validation, configuration(trial.source, 42))


def _metrics(name: str, state: dict, data: Pairs, prefix: str) -> dict:
    predicted = predict(name, state, data.x)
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
