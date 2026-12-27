"""Prepare NN-001 development data. Only the split routine needs the full X column."""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from .analysis import split_indices

Column = NDArray[np.float64]


def _column(values: ArrayLike) -> Column:
    data = np.asarray(values, dtype=np.float64)
    if data.ndim == 1:
        data = data[:, None]
    if data.ndim != 2 or data.shape[1] != 1 or not data.size:
        raise ValueError("expected one nonempty numerical column")
    if not np.isfinite(data).all():
        raise ValueError("expected finite measurements")
    return data


@dataclass(frozen=True)
class Standardizer:
    """Frozen population statistics in original measurement units."""

    mean: float
    scale: float
    correction: float

    def transform(self, values: ArrayLike) -> Column:
        data = _column(values)
        try:
            with np.errstate(over="raise", invalid="raise"):
                return ((data - self.mean) - self.correction) / self.scale
        except FloatingPointError as exc:
            raise ValueError("rescale measurements before normalization") from exc

    def inverse(self, values: ArrayLike) -> Column:
        data = _column(values)
        try:
            with np.errstate(over="raise", invalid="raise"):
                return (data * self.scale + self.correction) + self.mean
        except FloatingPointError as exc:
            raise ValueError("inverse normalization exceeds numerical range") from exc


def _fit_standardizer(training: Column) -> Standardizer:
    # Use the same robust scalar statistics as inspection. Avoid squaring
    # unscaled Float64 values and retain a mean that falls between floats.
    values = training[:, 0].tolist()
    mean = statistics.mean(values)
    scale = statistics.pstdev(values)
    if scale == 0:
        if min(values) != max(values):
            raise ValueError("rescale measurements: training deviation underflow")
        scale = 1.0
    correction = statistics.mean(v - mean for v in values)
    return Standardizer(mean, scale, correction)


@dataclass(frozen=True)
class Pairs:
    x: Column
    y: Column


@dataclass(frozen=True)
class TrainingData:
    train: Pairs
    validation: Pairs
    x_scaler: Standardizer
    y_scaler: Standardizer
    split_seed: int | None = None


def prepare_training(
    xs: Sequence[float], ys: Sequence[float], *, seed: int = 42
) -> TrainingData:
    """Build detached (n, 1) arrays. Never fetch test targets or retain test inputs."""
    if len(xs) != len(ys):
        raise ValueError("input and target counts must match")
    inputs = _column(xs)
    train, validation, _ = split_indices(inputs[:, 0].tolist(), seed)

    # Gather by index before converting targets. Even a lazy target source
    # can withhold the test partition from this stage entirely.
    train_x = inputs[train]
    train_y = _column([ys[i] for i in train])
    x_scaler = _fit_standardizer(train_x)
    y_scaler = _fit_standardizer(train_y)

    def normalized(x: Column, y: Column) -> Pairs:
        pairs = Pairs(x_scaler.transform(x), y_scaler.transform(y))
        pairs.x.flags.writeable = False
        pairs.y.flags.writeable = False
        return pairs

    return TrainingData(
        train=normalized(train_x, train_y),
        validation=normalized(inputs[validation], _column([ys[i] for i in validation])),
        x_scaler=x_scaler,
        y_scaler=y_scaler,
        split_seed=int(seed),
    )
