"""Candidate fitting, prediction and the fixed Stage 7 decision rules."""

from dataclasses import asdict
from time import perf_counter

import numpy as np

from .lifecycle import TrainingConfig, train
from .neural import NN001
from .regression import Model, fit
from .training import Column, Pairs, Standardizer, normalize_pairs

POLICIES = ("validation", "economy", "simple")
PARAMETERS = {"mean": 1, "linear": 2, "square-root": 2, "quadratic": 3, "NN001": 321}
TOLERANCE = 1e-12
COST_BAND = 0.02
SIZE_BAND = 0.01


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


def fit_candidate(
    name: str, training: Pairs, validation: Pairs, config: TrainingConfig
) -> dict:
    start = perf_counter()
    if name == "NN001":
        data = normalize_pairs(training, validation)
        result = train(data, config=config)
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
    return dict(parameters=PARAMETERS[name], fit_seconds=perf_counter() - start, state=state)


def predict(name: str, state: dict, x: Column) -> list[float]:
    if name == "NN001":
        net = NN001(**{k: np.asarray(a, dtype=np.float64) for k, a in state["weights"].items()})
        z = Standardizer(**state["x"]).transform(x)
        predicted = Standardizer(**state["y"]).inverse(net.forward(z).output)[:, 0].tolist()
    elif name == "mean":
        predicted = [state["mean"]] * len(x)
    else:
        model = Model(**state)
        predicted = [model.predict(v) for v in x[:, 0].tolist()]
    return predicted
