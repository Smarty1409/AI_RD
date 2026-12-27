"""Fixed-rate gradient descent for NN-001. No persistent optimizer state."""

import math
from dataclasses import dataclass
from numbers import Integral, Real

import numpy as np
from numpy.typing import ArrayLike

from .neural import Network, _batch, _check, mean_squared_error


@dataclass(frozen=True)
class Update:
    """The new network and MSE on the supplied rows before and after updating."""

    network: Network
    loss_before: float
    loss_after: float
    steps: int


def _checked_loss(loss: float) -> float:
    if not math.isfinite(loss) or loss < 0:
        raise ValueError("expected a finite, nonnegative loss")
    return loss


def _loss(network: Network, inputs: ArrayLike, targets: ArrayLike) -> float:
    return _checked_loss(mean_squared_error(network.forward(inputs).output, targets))


def gradient_step(
    network: Network, inputs: ArrayLike, targets: ArrayLike, *, learning_rate: float = 0.01
) -> Update:
    """Propose one simultaneous update. Never write into the caller's network."""
    if isinstance(learning_rate, bool) or not isinstance(learning_rate, Real):
        raise ValueError("learning_rate must be a positive finite number")
    try:
        rate = float(learning_rate)
    except OverflowError as exc:
        raise ValueError("learning_rate exceeds Float64 range") from exc
    if not math.isfinite(rate) or rate <= 0:
        raise ValueError("learning_rate must be a positive finite number")

    before, gradients = network.loss_and_gradients(inputs, targets)
    _checked_loss(before)
    parameters = vars(network)
    if gradients.keys() != parameters.keys():
        raise ValueError("expected exactly one gradient for every parameter group")

    # Stage 3 already averages over the batch, including a short final batch.
    proposed = {}
    try:
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            for name, param in parameters.items():
                gradient = gradients[name]
                _check(f"{name} gradient", gradient, param.shape)
                proposed[name] = param - rate * gradient
    except FloatingPointError as exc:
        raise ValueError("parameter update exceeds Float64 range") from exc

    # The constructor also checks the proposed shapes, dtypes and finite values.
    candidate = type(network)(**proposed)
    if all(np.array_equal(param, proposed[name]) for name, param in parameters.items()):
        if any(np.any(g) for g in gradients.values()):
            raise ValueError("nonzero update lost to Float64 rounding; check learning_rate")
    after = _loss(candidate, inputs, targets)
    if after > before and not math.isclose(after, before, rel_tol=1e-12):
        raise ValueError(
            f"batch loss increased from {before:.8g} to {after:.8g}; "
            "retry with a smaller learning_rate"
        )
    return Update(candidate, before, after, 1)


def mini_batch_pass(
    network: Network,
    inputs: ArrayLike,
    targets: ArrayLike,
    *,
    learning_rate: float = 0.01,
    batch_size: int = 32,
    seed: int = 42,
) -> Update:
    """Shuffle paired rows once and update on each batch, returning only a complete pass."""
    if isinstance(batch_size, bool) or not isinstance(batch_size, Integral) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    if isinstance(seed, bool) or not isinstance(seed, Integral) or seed < 0:
        raise ValueError("seed must be a nonnegative integer")

    x, y = _batch("input", inputs), _batch("target", targets)
    before = _loss(network, x, y)
    order = np.random.default_rng(int(seed)).permutation(len(x))
    size = int(batch_size)
    current = network
    steps = 0
    for start in range(0, len(x), size):
        indices = order[start : start + size]
        try:
            update = gradient_step(current, x[indices], y[indices], learning_rate=learning_rate)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"batch {steps + 1}: {exc}") from exc
        current = update.network
        steps += 1
    return Update(current, before, _loss(current, x, y), steps)
