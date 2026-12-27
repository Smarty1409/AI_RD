"""Exhaustive numerical checks for small NN-001 reference batches."""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike

from .neural import Network, Matrix


@dataclass(frozen=True, eq=False)
class GradientCheck:
    analytical: Matrix
    numerical: Matrix

    @property
    def discrepancy(self) -> float:
        """Relative L2 difference, defined as zero for two all-zero gradients."""
        a, b = self.analytical, self.numerical
        scale = max(float(np.max(np.abs(a))), float(np.max(np.abs(b))))
        if scale == 0:
            return 0.0
        a, b = a / scale, b / scale
        return float(np.linalg.norm(a - b) / (np.linalg.norm(a) + np.linalg.norm(b)))


def check_gradients(
    network: Network, inputs: ArrayLike, targets: ArrayLike, *, step: float = 1e-5
) -> dict[str, GradientCheck]:
    """Compare all derivatives with centered differences on a private copy."""
    if not math.isfinite(step) or step <= 0:
        raise ValueError("step must be positive and finite")
    _, analytical = network.loss_and_gradients(inputs, targets)
    x = np.asarray(inputs, dtype=np.float64)
    y = np.asarray(targets, dtype=np.float64)[:, 0].tolist()
    probe = type(network)(**{name: param.copy() for name, param in vars(network).items()})

    def reference_loss() -> float:
        # Deliberately independent of the vectorized MSE and its derivative.
        output = probe.forward(x).output[:, 0].tolist()
        try:
            return math.fsum((p - t) ** 2 for p, t in zip(output, y, strict=True)) / len(y)
        except OverflowError as exc:
            raise ValueError("reference loss exceeds Float64 range") from exc

    checks = {}
    for name, param in vars(probe).items():
        numerical = np.empty_like(param)
        for index in np.ndindex(param.shape):
            original = float(param[index])
            h = step * max(1.0, abs(original))
            plus, minus = original + h, original - h
            if not minus < original < plus or not math.isfinite(plus - minus):
                raise ValueError(f"unrepresentable finite-difference step for {name}{index}")
            param[index] = plus
            upper = reference_loss()
            param[index] = minus
            lower = reference_loss()
            param[index] = original
            derivative = (upper - lower) / (plus - minus)
            if not math.isfinite(derivative):
                raise ValueError(f"nonfinite numerical gradient for {name}{index}")
            numerical[index] = derivative
        checks[name] = GradientCheck(analytical[name], numerical)
    return checks
