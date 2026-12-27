"""Select on validation data, then evaluate the selected fit on unseen inputs."""

import math
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

from .analysis import load_pairs
from .regression import Model, fit


@dataclass(frozen=True)
class Scores:
    mae: float
    rmse: float
    r2: float | None


@dataclass(frozen=True)
class Prediction:
    x: float
    predicted: float
    extrapolation: bool
    actual: float | None = None


@dataclass(frozen=True)
class Comparison:
    x: str
    y: str
    seed: int
    training_rows: int
    validation_rows: int
    training_range: tuple[float, float]
    validation: dict[str, Scores]
    skipped: dict[str, str]
    model: Model
    test: Scores
    held_out: list[Prediction]
    prediction: Prediction | None


def _score(actual: list[float], predicted: list[float]) -> Scores:
    errors = [abs(a - p) for a, p in zip(actual, predicted, strict=True)]
    if not all(map(math.isfinite, errors)):
        raise ValueError("rescale target values before computing errors")
    mae = statistics.mean(errors)
    error_norm = math.hypot(*errors)
    rmse = error_norm / math.sqrt(len(errors))
    mean = statistics.mean(actual)
    total_norm = math.hypot(*(v - mean for v in actual))
    r2 = 1 - (error_norm / total_norm) ** 2 if total_norm else None
    if not math.isfinite(error_norm) or not math.isfinite(total_norm) or (
        r2 is not None and not math.isfinite(r2)
    ):
        raise ValueError("rescale target values before computing scores")
    return Scores(mae, rmse, r2)


def _split(xs: list[float], seed: int) -> tuple[list[int], list[int], list[int]]:
    # Keep replicate measurements together. Sorting makes group membership
    # independent of input file order. Never use targets to create the split.
    groups = sorted(set(xs))
    if len(groups) < 5:
        raise ValueError("comparison requires at least 5 distinct input values")
    random.Random(seed).shuffle(groups)
    size = max(1, round(len(groups) * 0.15))
    test_inputs = set(groups[:size])
    validation_inputs = set(groups[size : 2 * size])
    train, validation, test = [], [], []
    for index, x in enumerate(xs):
        if x in test_inputs:
            test.append(index)
        elif x in validation_inputs:
            validation.append(index)
        else:
            train.append(index)
    return train, validation, test


def compare_csv(
    path: Path, x: str, y: str, *, seed: int = 42, predict: float | None = None
) -> Comparison:
    xs, ys = load_pairs(path, x, y)
    train, validation, test = _split(xs, seed)
    train_x = [xs[i] for i in train]
    train_y = [ys[i] for i in train]
    val_y = [ys[i] for i in validation]
    scores: dict[str, Scores] = {}
    skipped: dict[str, str] = {}
    best = None
    tolerance = 1e-12 * statistics.pstdev(train_y)
    for family in ("linear", "square-root", "quadratic"):
        # Eligible models must cover the entire observed input domain.
        if family == "square-root" and min(xs) < 0:
            skipped[family] = "negative inputs in the dataset"
            continue
        try:
            candidate = fit(family, train_x, train_y)
            metrics = _score(val_y, [candidate.predict(xs[i]) for i in validation])
        except ValueError as exc:
            skipped[family] = str(exc)
            continue
        scores[family] = metrics
        if best is None or metrics.rmse + tolerance < scores[best.family].rmse:
            best = candidate
    if best is None:
        raise ValueError("no valid fit: " + "; ".join(skipped.values()))

    low, high = min(train_x), max(train_x)

    def prediction(v: float, actual: float | None = None) -> Prediction:
        return Prediction(v, best.predict(v), not low <= v <= high, actual)

    held_out = [prediction(xs[i], ys[i]) for i in test]
    test_scores = _score([ys[i] for i in test], [p.predicted for p in held_out])
    return Comparison(
        x=x,
        y=y,
        seed=seed,
        training_rows=len(train),
        validation_rows=len(validation),
        training_range=(low, high),
        validation=scores,
        skipped=skipped,
        model=best,
        test=test_scores,
        held_out=held_out,
        prediction=prediction(predict) if predict is not None else None,
    )
