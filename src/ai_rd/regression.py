"""Least-squares fits for a single numerical input and target."""

import math
import statistics
from dataclasses import dataclass


@dataclass(frozen=True)
class Model:
    """Coefficients act on z = (feature(x) - center) / scale."""

    family: str
    center: float
    scale: float
    intercept: float
    slope: float
    curvature: float = 0.0

    def predict(self, x: float) -> float:
        if not math.isfinite(x):
            raise ValueError("prediction input must be finite")
        if self.family == "square-root":
            if x < 0:
                raise ValueError("square-root prediction requires a nonnegative input")
            x = math.sqrt(x)
        z = (x - self.center) / self.scale
        value = self.intercept + z * (self.slope + z * self.curvature)
        if not math.isfinite(value):
            raise ValueError("prediction out of numerical range")
        return value


def fit(family: str, xs: list[float], ys: list[float]) -> Model:
    """Fit a line, a parabola, or a line in sqrt(x), including an intercept."""
    if family not in ("linear", "square-root", "quadratic"):
        raise ValueError(f"unknown model family {family!r}")
    if not xs or len(xs) != len(ys):
        raise ValueError("expected nonempty, paired observations")
    if not all(map(math.isfinite, xs)) or not all(map(math.isfinite, ys)):
        raise ValueError("training values must be finite")
    if family == "square-root" and min(xs) < 0:
        raise ValueError("square-root regression requires nonnegative inputs")

    feature = [math.sqrt(x) for x in xs] if family == "square-root" else xs
    required = 3 if family == "quadratic" else 2
    if len(set(feature)) < required:
        raise ValueError(f"{family} requires {required} distinct training inputs")

    # Transform using training observations only. Keep this basis for prediction
    # to avoid cancellation when x has a large offset but a small spread.
    center = statistics.mean(feature)
    scale = max(abs(v - center) for v in feature)
    if not math.isfinite(scale):
        raise ValueError("rescale the input column before fitting")
    z = [(v - center) / scale for v in feature]
    y_mean = statistics.mean(ys)
    dy = [y - y_mean for y in ys]
    slope, offset = statistics.linear_regression(z, dy)
    curvature = 0.0
    if family == "quadratic":
        # Project z² onto [1, z]. Its residual is orthogonal to the line,
        # so the remaining coefficient is a one-dimensional least-squares fit.
        squares = [v * v for v in z]
        m, b = statistics.linear_regression(z, squares)
        q = [v * v - (m * v + b) for v in z]
        norm = math.sumprod(q, q)
        if norm <= 1e-24 * math.sumprod(squares, squares):
            raise ValueError("quadratic fit is ill-conditioned at this input resolution")
        residuals = [y - (slope * v + offset) for v, y in zip(z, dy, strict=True)]
        curvature = math.sumprod(q, residuals) / norm
        slope -= curvature * m
        offset -= curvature * b
    intercept = y_mean + offset
    if not all(map(math.isfinite, (intercept, slope, curvature))):
        raise ValueError("rescale the target column before fitting")
    return Model(family, center, scale, intercept, slope, curvature)
