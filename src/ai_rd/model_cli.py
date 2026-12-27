"""FRIDAY development and inference workflows, imported only for model commands."""

import logging
import math
import platform
from dataclasses import asdict

import numpy as np

from . import checkpoint
from .analysis import load_pairs
from .candidates import PARAMETERS, fit_candidate, predict, select
from .comparison import Prediction, _score
from .lifecycle import TrainingConfig, _fingerprint
from .training import Pairs


def _label(name):
    return "NN-001" if name == "NN001" else name


def _read(path, x, y):
    xs, ys = load_pairs(path, x, y)
    return Pairs(np.asarray(xs)[:, None], np.asarray(ys)[:, None])


def _partition(data):
    return dict(rows=len(data.x), groups=checkpoint.input_groups(data.x[:, 0]),
                sha256=_fingerprint(data.x, data.y))


def develop(args):
    """Fit and choose with development data only. There is no test path here."""
    if args.output.exists() or args.output.is_symlink():
        raise FileExistsError(f"choose a new model path, file already exists: {args.output}")
    logging.info("Reading training and validation measurements")
    training = _read(args.training, args.x, args.y)
    validation = _read(args.validation, args.x, args.y)
    low, high = float(training.x.min()), float(training.x.max())
    if low == high:
        raise ValueError("training requires at least two distinct input values")
    if np.intersect1d(training.x, validation.x).size:
        raise ValueError("training and validation input groups overlap")
    config = TrainingConfig(
        epochs=args.epochs, learning_rate=args.learning_rate,
        batch_size=max(1, len(training.x) // 14) if args.batch_size is None else args.batch_size,
        initial_seed=args.initial_seed, shuffle_seed=args.shuffle_seed,
        patience=args.patience, min_delta=args.min_delta,
    )
    neural_only = args.strategy == "neural"
    names = ("NN001",) if neural_only else tuple(PARAMETERS)
    summaries, states, skipped = {}, {}, {}
    for name in names:
        if name == "square-root" and min(low, validation.x.min()) < 0:
            skipped[name] = "negative input in training or validation"
            continue
        logging.info("Fitting %s", _label(name))
        try:
            fitted = fit_candidate(name, training, validation, config)
            state = fitted.pop("state")
            # Keep machine timing out of the deterministic inference artifact.
            fitted.pop("fit_seconds")
            for label, pairs in (("training", training), ("validation", validation)):
                predictions = predict(name, state, pairs.x)
                fitted[label] = asdict(_score(pairs.y[:, 0].tolist(), predictions))
        except (ValueError, ArithmeticError) as exc:
            if neural_only:
                raise
            skipped[name] = str(exc)
            continue
        states[name], summaries[name] = state, fitted

    if neural_only:
        winner = "NN001"
    else:
        choices = select(
            {k: v["validation"]["rmse"] for k, v in summaries.items()},
            {k: v["parameters"] for k, v in summaries.items()},
            float(np.std(training.y)),
        )
        winner = choices[args.strategy]
        if winner is None:
            raise ValueError("no eligible baseline for the requested strategy")
    return dict(
        format=checkpoint.FORMAT, model=winner, state=states[winner],
        architecture=checkpoint.NEURAL_ARCHITECTURE if winner == "NN001" else winner,
        x=args.x, y=args.y, training=_partition(training), validation=_partition(validation),
        training_range=[low, high], strategy=args.strategy, config=asdict(config),
        runtime=dict(python=platform.python_version(), numpy=np.__version__, machine=platform.machine()),
        candidates=summaries, skipped=skipped,
    )


def _infer(model, xs):
    if not all(map(math.isfinite, xs)):
        raise ValueError("prediction inputs must be finite")
    low, high = model["training_range"]
    values = predict(model["model"], model["state"], np.asarray(xs, dtype=np.float64)[:, None])
    return [Prediction(x, y, not low <= x <= high) for x, y in zip(xs, values, strict=True)]


def evaluate(model, path):
    """Score only the saved state. No fit, ranking, scaler estimation or model writes."""
    xs, ys = load_pairs(path, model["x"], model["y"])
    groups = set(checkpoint.input_groups(xs))
    for part in ("training", "validation"):
        if not groups.isdisjoint(model[part]["groups"]):
            raise ValueError(f"test and {part} input groups overlap. Use unseen test inputs.")
    rows = _infer(model, xs)
    report = {"rows": len(rows), **asdict(_score(ys, [r.predicted for r in rows]))}
    for label, outside in (("interpolation", False), ("extrapolation", True)):
        indices = [i for i, r in enumerate(rows) if r.extrapolation == outside]
        if indices:
            scores = _score([ys[i] for i in indices], [rows[i].predicted for i in indices])
            report[label] = {"rows": len(indices), **asdict(scores)}
    return report


def run(args):
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        if args.command in ("train", "select"):
            data = develop(args)
            checkpoint.save(args.output, data)
            logging.info("Saved %s", _label(data["model"]))
            return dict(
                model=_label(data["model"]), output=str(args.output), strategy=data["strategy"],
                training_rows=data["training"]["rows"], validation_rows=data["validation"]["rows"],
                training_range=data["training_range"], config=data["config"],
                candidates={_label(k): v for k, v in data["candidates"].items()},
                skipped={_label(k): v for k, v in data["skipped"].items()},
            )
        logging.info("Loading FRIDAY model")
        model = checkpoint.load(args.model)
        result = dict(model=_label(model["model"]), x=model["x"], y=model["y"],
                      training_range=model["training_range"])
        if args.command == "evaluate":
            result["test"] = evaluate(model, args.test)
        else:
            result["predictions"] = [asdict(p) for p in _infer(model, args.values)]
        return result
