"""NN-001: a Float64 1 → 16 → 16 → 1 feedforward network."""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

Matrix = NDArray[np.float64]


def _check(name: str, value: Matrix, shape: tuple[int, int]) -> None:
    if not isinstance(value, np.ndarray) or value.dtype != np.float64:
        raise TypeError(f"{name} must be a Float64 array")
    if value.shape != shape:
        raise ValueError(f"{name} must have shape {shape}, got {value.shape}")
    if not np.isfinite(value).all():
        raise ValueError(f"{name} must contain only finite values")


def _affine(x: Matrix, weight: Matrix, bias: Matrix, layer: str) -> Matrix:
    try:
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            result = x @ weight + bias
    except FloatingPointError as exc:
        raise ValueError(f"{layer} exceeds Float64 range") from exc
    # Check before tanh so that saturation cannot hide nonfinite arithmetic.
    _check(layer, result, (len(x), weight.shape[1]))
    return result


@dataclass(frozen=True, eq=False)
class ForwardPass:
    hidden1: Matrix
    hidden2: Matrix
    output: Matrix


@dataclass(frozen=True, eq=False)
class NN001:
    w1: Matrix
    b1: Matrix
    w2: Matrix
    b2: Matrix
    w3: Matrix
    b3: Matrix

    @classmethod
    def initialize(cls, seed: int = 42) -> "NN001":
        """Draw independent Xavier uniform weights with a private random stream."""
        if isinstance(seed, bool) or not isinstance(seed, (int, np.integer)) or seed < 0:
            raise ValueError("seed must be a nonnegative integer")
        rng = np.random.default_rng(int(seed))

        def weights(fan_in: int, fan_out: int) -> Matrix:
            limit = math.sqrt(6.0 / (fan_in + fan_out))
            return rng.uniform(-limit, limit, size=(fan_in, fan_out))

        return cls(
            w1=weights(1, 16),
            b1=np.zeros((1, 16), dtype=np.float64),
            w2=weights(16, 16),
            b2=np.zeros((1, 16), dtype=np.float64),
            w3=weights(16, 1),
            b3=np.zeros((1, 1), dtype=np.float64),
        )

    def __post_init__(self) -> None:
        self._validate_parameters()

    def _validate_parameters(self) -> None:
        _check("w1", self.w1, (1, 16))
        _check("b1", self.b1, (1, 16))
        _check("w2", self.w2, (16, 16))
        _check("b2", self.b2, (1, 16))
        _check("w3", self.w3, (16, 1))
        _check("b3", self.b3, (1, 1))

    def forward(self, inputs: ArrayLike) -> ForwardPass:
        """Evaluate a nonempty (n, 1) batch without changing the input or parameters."""
        x = np.asarray(inputs)
        if x.ndim != 2 or x.shape[1] != 1 or not len(x):
            raise ValueError("input must have shape (n, 1) with n > 0")
        if x.dtype.kind not in "iuf":
            raise TypeError("input must contain real numbers")
        with np.errstate(over="ignore"):
            x = x.astype(np.float64, copy=False)
        _check("input", x, (len(x), 1))

        # Array contents and shapes can change even on a frozen dataclass.
        self._validate_parameters()
        hidden1 = np.tanh(_affine(x, self.w1, self.b1, "hidden layer 1"))
        hidden2 = np.tanh(_affine(hidden1, self.w2, self.b2, "hidden layer 2"))
        output = _affine(hidden2, self.w3, self.b3, "output")
        return ForwardPass(hidden1, hidden2, output)
