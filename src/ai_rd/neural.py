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


def _batch(name: str, values: ArrayLike) -> Matrix:
    data = np.asarray(values)
    if data.ndim != 2 or data.shape[1] != 1 or not len(data):
        raise ValueError(f"{name} must have shape (n, 1) with n > 0")
    if data.dtype.kind not in "iuf":
        raise TypeError(f"{name} must contain real numbers")
    with np.errstate(over="ignore"):
        data = data.astype(np.float64, copy=False)
    _check(name, data, (len(data), 1))
    return data


def _residuals(predictions: Matrix, targets: ArrayLike) -> Matrix:
    y = _batch("target", targets)
    if predictions.shape != y.shape:
        raise ValueError("predictions and targets must have identical batch shapes")
    try:
        with np.errstate(over="raise", invalid="raise"):
            return predictions - y
    except FloatingPointError as exc:
        raise ValueError("residuals exceed Float64 range") from exc


def _mse(errors: Matrix) -> float:
    # Individual squares can overflow even when the mean is representable.
    peak = float(np.max(np.abs(errors)))
    if peak == 0:
        return 0.0
    with np.errstate(under="ignore"):
        scaled = float(np.mean(np.square(errors / peak)))
    loss = peak * (peak * scaled)
    if not math.isfinite(loss) or loss == 0:
        raise ValueError("nonzero MSE outside Float64 range; rescale measurements")
    return loss


def mean_squared_error(predictions: ArrayLike, targets: ArrayLike) -> float:
    """Mean squared error of two finite (n, 1) columns, without broadcasting."""
    return _mse(_residuals(_batch("prediction", predictions), targets))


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
        return self._forward(_batch("input", inputs))

    def _forward(self, x: Matrix) -> ForwardPass:
        # Array contents and shapes can change even on a frozen dataclass.
        self._validate_parameters()
        hidden1 = np.tanh(_affine(x, self.w1, self.b1, "hidden layer 1"))
        hidden2 = np.tanh(_affine(hidden1, self.w2, self.b2, "hidden layer 2"))
        output = _affine(hidden2, self.w3, self.b3, "output")
        return ForwardPass(hidden1, hidden2, output)

    def loss_and_gradients(
        self, inputs: ArrayLike, targets: ArrayLike
    ) -> tuple[float, dict[str, Matrix]]:
        """Compute MSE and all six parameter derivatives without updating the network."""
        x = _batch("input", inputs)
        state = self._forward(x)
        errors = _residuals(state.output, targets)
        loss = _mse(errors)
        try:
            with np.errstate(over="raise", invalid="raise", under="ignore"):
                # Average once, at the linear output. For h = tanh(z), dh/dz = 1 - h².
                d3 = errors * (2.0 / len(x))
                d2 = (d3 @ self.w3.T) * (1.0 - state.hidden2**2)
                d1 = (d2 @ self.w2.T) * (1.0 - state.hidden1**2)
                gradients = {
                    "w1": x.T @ d1,
                    "b1": d1.sum(axis=0, keepdims=True),
                    "w2": state.hidden1.T @ d2,
                    "b2": d2.sum(axis=0, keepdims=True),
                    "w3": state.hidden2.T @ d3,
                    "b3": d3.sum(axis=0, keepdims=True),
                }
        except FloatingPointError as exc:
            raise ValueError("backpropagation exceeds Float64 range") from exc
        for name, gradient in gradients.items():
            _check(f"{name} gradient", gradient, getattr(self, name).shape)
        return loss, gradients
