"""NN-001 training and validation. No test partition enters this module."""

import hashlib
import json
import math
import os
import platform
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import NamedTuple

import numpy as np

from .neural import Compact, NN001, Network, Shallow, Matrix
from .optimization import _checked_loss, _loss, mini_batch_pass
from .training import Standardizer, TrainingData


@dataclass(frozen=True)
class TrainingConfig:
    epochs: int = 2000
    batch_size: int = 32
    learning_rate: float = 0.01
    patience: int = 100
    min_delta: float = 1e-6
    initial_seed: int = 42
    shuffle_seed: int = 42

    def __post_init__(self) -> None:
        for name in ("epochs", "batch_size", "patience", "initial_seed", "shuffle_seed"):
            minimum = 0 if name.endswith("seed") else 1
            value = getattr(self, name)
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} must be an integer >= {minimum}")
        for name in ("learning_rate", "min_delta"):
            value = getattr(self, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if self.learning_rate == 0:
            raise ValueError("learning_rate must be positive")


class Epoch(NamedTuple):
    epoch: int
    train_loss: float
    validation_loss: float


@dataclass(frozen=True)
class TrainingResult:
    network: Network
    best_epoch: int
    history: tuple[Epoch, ...]
    stop_reason: str
    config: TrainingConfig
    x_scaler: Standardizer
    y_scaler: Standardizer
    provenance: dict[str, str | int | None]

    @property
    def best(self) -> Epoch:
        return self.history[self.best_epoch]


def _fingerprint(*arrays: Matrix) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        digest.update(str(array.shape).encode())
        digest.update(array.astype("<f8", copy=False).tobytes())
    return digest.hexdigest()


def _copy(network: Network) -> Network:
    return type(network)(**{name: param.copy() for name, param in vars(network).items()})


def _save(path: Path, result: TrainingResult) -> None:
    """Replace a checkpoint only after the complete archive has been written."""
    metadata = {
        "format": "nn001-v1",
        "architecture": type(result.network).__name__,
        "config": asdict(result.config),
        "x_scaler": asdict(result.x_scaler),
        "y_scaler": asdict(result.y_scaler),
        "provenance": result.provenance,
        "best_epoch": result.best_epoch,
        "stop_reason": result.stop_reason,
    }
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    temp_path = Path(tmp.name)
    try:
        with tmp:
            np.savez(
                tmp,
                metadata=json.dumps(metadata, allow_nan=False),
                history=np.asarray(result.history, dtype=np.float64),
                **vars(result.network),
            )
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def load_checkpoint(path: str | Path) -> TrainingResult:
    """Restore the selected weights, scalers, run settings and recorded losses."""
    with np.load(path, allow_pickle=False) as archive:
        meta = json.loads(archive["metadata"].item())
        if meta["format"] != "nn001-v1":
            raise ValueError("unsupported NN-001 checkpoint format")
        classes = {cls.__name__: cls for cls in (NN001, Compact, Shallow)}
        model = classes.get(meta.get("architecture", "NN001"))
        if model is None:
            raise ValueError("unknown checkpoint architecture")
        network = model(**{f.name: archive[f.name] for f in fields(model)})
        rows = archive["history"]
    if (
        rows.ndim != 2 or rows.shape[1] != 3 or not len(rows)
        or not np.isfinite(rows).all() or (rows < 0).any()
        or not np.array_equal(rows[:, 0], np.arange(len(rows)))
    ):
        raise ValueError("invalid checkpoint history")
    best_epoch = meta["best_epoch"]
    if type(best_epoch) is not int or best_epoch != np.argmin(rows[:, 2]):
        raise ValueError("checkpoint does not identify the best validation epoch")
    x_scaler = Standardizer(**meta["x_scaler"])
    y_scaler = Standardizer(**meta["y_scaler"])
    for scaler in (x_scaler, y_scaler):
        if scaler.scale <= 0 or not all(map(math.isfinite, vars(scaler).values())):
            raise ValueError("invalid checkpoint scaler")
    return TrainingResult(
        network=network,
        best_epoch=best_epoch,
        history=tuple(Epoch(int(i), float(t), float(v)) for i, t, v in rows),
        stop_reason=meta["stop_reason"],
        config=TrainingConfig(**meta["config"]),
        x_scaler=x_scaler,
        y_scaler=y_scaler,
        provenance=meta["provenance"],
    )


def train(
    data: TrainingData,
    *,
    config: TrainingConfig = TrainingConfig(),
    initial_network: Network | None = None,
    checkpoint_path: str | Path | None = None,
) -> TrainingResult:
    """Return the lowest-validation-MSE model, including the epoch-zero baseline."""
    train_rows, validation = data.train, data.validation
    if np.intersect1d(train_rows.x, validation.x).size:
        raise ValueError("training and validation input groups overlap")
    current = (
        NN001.initialize(config.initial_seed) if initial_network is None else _copy(initial_network)
    )
    initial = Epoch(
        0,
        _loss(current, train_rows.x, train_rows.y),
        _loss(current, validation.x, validation.y),
    )
    history = [initial]
    best_network = _copy(current)
    best_epoch = anchor = 0
    provenance = {
        "python": platform.python_version(),
        "numpy": np.__version__,
        "machine": platform.machine(),
        "split_seed": data.split_seed,
        "initialization": "seeded" if initial_network is None else "supplied",
        "initial_sha256": _fingerprint(*vars(current).values()),
        "train_sha256": _fingerprint(train_rows.x, train_rows.y),
        "validation_sha256": _fingerprint(validation.x, validation.y),
        "train_rows": len(train_rows.x),
        "validation_rows": len(validation.x),
    }

    def snapshot(reason: str) -> TrainingResult:
        return TrainingResult(
            best_network, best_epoch, tuple(history), reason, config,
            data.x_scaler, data.y_scaler, provenance,
        )

    path = Path(checkpoint_path) if checkpoint_path is not None else None
    if path is not None:
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"choose a new checkpoint path: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        _save(path, snapshot("checkpoint"))

    reason = "max_epochs"
    for epoch in range(1, config.epochs + 1):
        try:
            update = mini_batch_pass(
                current, train_rows.x, train_rows.y,
                learning_rate=config.learning_rate, batch_size=config.batch_size,
                seed=config.shuffle_seed + epoch - 1,
            )
            current = update.network
            train_loss = _checked_loss(update.loss_after)
            validation_loss = _loss(current, validation.x, validation.y)
        except (ValueError, FloatingPointError, OverflowError) as exc:
            raise ValueError(f"epoch {epoch}: {exc}") from exc
        history.append(Epoch(epoch, train_loss, validation_loss))

        # Every strict minimum is worth saving. Only a meaningful improvement
        # relative to the last patience reset earns another full patience window.
        if validation_loss < history[best_epoch].validation_loss:
            best_epoch, best_network = epoch, _copy(current)
            if path is not None:
                _save(path, snapshot("checkpoint"))
        if history[anchor].validation_loss - validation_loss > config.min_delta:
            anchor = epoch
        if epoch - anchor >= config.patience:
            reason = "early_stopping"
            break

    result = snapshot(reason)
    if path is not None:
        _save(path, result)
    return result
