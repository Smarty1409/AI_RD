"""Versioned, data-only FRIDAY inference files. No pickle or dynamic imports."""

import hashlib
import json
import math
import os
import re
from dataclasses import fields
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from .analysis import MAX_ROWS
from .candidates import PARAMETERS, POLICIES, predict
from .lifecycle import TrainingConfig
from .neural import NN001
from .regression import Model

FORMAT = "friday-model-v1"
MAX_BYTES = 4 * 1024 * 1024
NEURAL_ARCHITECTURE = "NN-001 float64 1 -> tanh(16) -> tanh(16) -> linear(1)"
_DIGEST = re.compile("[0-9a-f]{64}")


def input_groups(xs) -> list[str]:
    """Bind exact Float64 input groups, including equivalent signed zeros."""
    return sorted({hashlib.sha256(float(x or 0.0).hex().encode()).hexdigest() for x in xs})


def _require(condition, detail):
    if not condition:
        raise ValueError(f"invalid checkpoint {detail}")


def _keys(obj, names):
    _require(type(obj) is dict and obj.keys() == set(names), "fields")


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _text(value):
    return type(value) is str and bool(value.strip()) and value.isprintable()


def _validate_state(name, state):
    if name == "NN001":
        _keys(state, ("weights", "x", "y"))
        for key in ("x", "y"):
            scaler = state[key]
            _keys(scaler, ("mean", "scale", "correction"))
            _require(all(map(_number, scaler.values())) and scaler["scale"] > 0, "scaler")
        _keys(state["weights"], (f.name for f in fields(NN001)))
        for matrix in state["weights"].values():
            _require(type(matrix) is list and all(
                type(row) is list and all(type(v) is float and math.isfinite(v) for v in row)
                for row in matrix
            ), "Float64 weights")
        # The network constructor also enforces all six exact tensor shapes.
        NN001(**{k: np.asarray(v, dtype=np.float64) for k, v in state["weights"].items()})
    elif name == "mean":
        _keys(state, ("mean",))
        _require(_number(state["mean"]), "constant")
    else:
        _keys(state, (f.name for f in fields(Model)))
        _require(state["family"] == name and all(
            _number(v) for k, v in state.items() if k != "family"
        ), "coefficients")
        _require(state["scale"] > 0 and (name == "quadratic" or state["curvature"] == 0),
                 "regression basis")


def _partition(part):
    _keys(part, ("rows", "sha256", "groups"))
    count, groups = part["rows"], part["groups"]
    _require(type(count) is int and 1 <= count <= MAX_ROWS, "row count")
    _require(_DIGEST.fullmatch(part["sha256"]), "data fingerprint")
    _require(type(groups) is list and 1 <= len(groups) <= count
             and all(_DIGEST.fullmatch(v) for v in groups)
             and groups == sorted(set(groups)), "input fingerprints")
    return set(groups)


def _validate_candidate(name, summary, config):
    expected = {"parameters", "training", "validation"}
    if name == "NN001":
        expected.update(("best_epoch", "epochs", "stop_reason"))
    _keys(summary, expected)
    _require(type(summary["parameters"]) is int and summary["parameters"] == PARAMETERS[name],
             "parameter count")
    for part in ("training", "validation"):
        scores = summary[part]
        _keys(scores, ("mae", "rmse", "r2"))
        _require(all(_number(scores[m]) and scores[m] >= 0 for m in ("mae", "rmse"))
                 and (scores["r2"] is None or _number(scores["r2"]) and scores["r2"] <= 1),
                 "metrics")
    if name == "NN001":
        best, epochs = summary["best_epoch"], summary["epochs"]
        _require(type(best) is int and type(epochs) is int
                 and 0 <= best <= epochs <= config.epochs and epochs >= 1, "epochs")
        reason = summary["stop_reason"]
        _require((reason == "max_epochs" and epochs == config.epochs)
                 or (reason == "early_stopping" and epochs >= config.patience), "stop reason")


def _validate(data):
    _keys(data, ("format", "model", "architecture", "state", "x", "y", "training", "validation",
                 "training_range", "strategy", "config", "runtime", "candidates", "skipped"))
    _require(data["format"] == FORMAT, "format or version")
    name, strategy = data["model"], data["strategy"]
    _require(name in PARAMETERS, "model")
    expected = NEURAL_ARCHITECTURE if name == "NN001" else name
    _require(data["architecture"] == expected, "architecture")
    _validate_state(name, data["state"])
    _require(_text(data["x"]) and _text(data["y"]) and data["x"] != data["y"], "columns")
    _keys(data["runtime"], ("python", "numpy", "machine"))
    _require(all(map(_text, data["runtime"].values())), "runtime")
    training = _partition(data["training"])
    _require(training.isdisjoint(_partition(data["validation"])), "overlapping partitions")
    bounds = data["training_range"]
    _require(type(bounds) is list and len(bounds) == 2 and all(map(_number, bounds))
             and bounds[0] < bounds[1] and training.issuperset(input_groups(bounds)), "input range")
    _keys(data["config"], (f.name for f in fields(TrainingConfig)))
    config = TrainingConfig(**data["config"])
    scores, skipped = data["candidates"], data["skipped"]
    _require(strategy in (*POLICIES, "neural") and type(scores) is dict and name in scores
             and type(skipped) is dict and all(map(_text, skipped.values())), "selection")
    families = {"NN001"} if strategy == "neural" else set(PARAMETERS)
    _require(scores.keys() | skipped.keys() == families and not scores.keys() & skipped.keys()
             and not (strategy == "simple" and name == "NN001"), "candidate list")
    for family, result in scores.items():
        _validate_candidate(family, result, config)
    predict(name, data["state"], np.array(bounds, dtype=np.float64)[:, None])


def _encode(data):
    return json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate fields")
    return result


def load(path: Path) -> dict:
    with path.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    _require(len(raw) <= MAX_BYTES, "size (maximum 4 MiB)")
    try:
        envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        _keys(envelope, ("sha256", "payload"))
        data = envelope["payload"]
        _require(hashlib.sha256(_encode(data)).hexdigest() == envelope["sha256"], "checksum")
        _validate(data)
        return data
    except (ValueError, TypeError, OverflowError, RecursionError, KeyError, FloatingPointError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith("invalid checkpoint"):
            raise
        raise ValueError("invalid checkpoint data or incompatible FRIDAY model") from exc


def save(path: Path, data: dict) -> None:
    """Read back a fully flushed temporary file, then publish without replacing anything."""
    digest = hashlib.sha256(_encode(data)).hexdigest()
    payload = _encode({"sha256": digest, "payload": data})
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
            load(temp)
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)
