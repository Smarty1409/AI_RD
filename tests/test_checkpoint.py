"""Schema, integrity, precision and interrupted writes for FRIDAY model files."""

import hashlib
import json
import math
from argparse import Namespace
from dataclasses import asdict
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from ai_rd import checkpoint, model_cli
from ai_rd.candidates import predict
from ai_rd.lifecycle import TrainingConfig

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture(scope="module")
def neural(tmp_path_factory):
    return model_cli.develop(Namespace(
        output=tmp_path_factory.mktemp("checkpoints")/"new.json", strategy="neural",
        training=EXAMPLES/"sine-train.csv", validation=EXAMPLES/"sine-validation.csv",
        x="radians", y="signal", **asdict(TrainingConfig(epochs=3)),
    ))


def write_signed(path, data):
    # Bypass the writer's schema checks to exercise the loader even with a matching digest.
    raw = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    path.write_text(json.dumps(dict(sha256=hashlib.sha256(raw).hexdigest(), payload=data)))


@pytest.mark.parametrize("key,value", [
    ("format", "friday-model-v2"), ("model", "Compact"), ("architecture", "Shallow"),
    ("state.weights.w1", [[1.0]]), ("state.weights.b1", []),
    ("state.weights.w2", [[0.1], [0.2, 0.3]]), ("state.weights.b2", [[True]*16]),
    ("state.weights.w3", [[0.1]]), ("state.weights.b3", [["1.2"]]),
    ("state.x.scale", 0), ("state.y.scale", -1), ("state.y.correction", None),
    ("state.x.mean", "0.3"), ("config.learning_rate", -1), ("config", {}),
    ("candidates.NN001.parameters", 320), ("candidates.NN001.best_epoch", 999),
    ("candidates.NN001.epochs", 0), ("candidates.NN001.stop_reason", "wrong"),
    ("candidates.NN001.training.mae", -1), ("candidates.NN001.validation.r2", 1.01),
    ("training.groups", []), ("validation.groups", [None]), ("training.rows", True),
    ("training.sha256", "a"), ("training_range", [4, 2]), ("training_range", [-10, 10]),
    ("strategy", "simple"), ("runtime", {}), ("x", "signal"), ("extra", 42),
])
def test_rejects_invalid_schema_even_if_rehashed(tmp_path, neural, key, value):
    path = tmp_path/"bad"
    data = json.loads(json.dumps(neural))
    root = data
    *parents, field = key.split(".")
    for parent in parents:
        root = root[parent]
    root[field] = value
    write_signed(path, data)
    with pytest.raises(ValueError, match="checkpoint"):
        checkpoint.load(path)


def test_checkpoint_cannot_claim_shared_training_validation_groups(tmp_path, neural):
    path = tmp_path/"overlap"
    write_signed(path, dict(neural, validation=neural["training"]))
    with pytest.raises(ValueError, match="overlapping"):
        checkpoint.load(path)


@pytest.mark.parametrize("raw", [
    b"", b"{", b"null", b"\xff\xfe", b"PK\x03\x04", b'{"payload":{},"payload":{},"sha256":""}',
    b'{"payload":NaN,"sha256":""}', b'{"payload":1e999,"sha256":""}', b"["*2000+b"]"*2000,
])
def test_non_models_truncation_invalid_utf8_nonfinite_duplicate_keys_and_depth(tmp_path, raw):
    path = tmp_path/"bad"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="checkpoint"):
        checkpoint.load(path)


def test_oversized_checkpoint_rejected_before_decoding(tmp_path, monkeypatch):
    path = tmp_path/"big"
    path.write_bytes(b" "* (checkpoint.MAX_BYTES + 1))
    monkeypatch.setattr(json, "loads", lambda *_: pytest.fail("oversized file parsed"))
    with pytest.raises(ValueError, match="size"):
        checkpoint.load(path)


def test_weight_bit_change_without_updated_checksum_rejected(tmp_path, neural):
    path = tmp_path/"corrupt"
    checkpoint.save(path, neural)
    doc = json.loads(path.read_text())
    bias = doc["payload"]["state"]["weights"]["b3"][0]
    bias[0] = math.nextafter(bias[0], math.inf)
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="checksum"):
        checkpoint.load(path)


@pytest.mark.parametrize("name,law", [("linear", lambda x: 4*x-9), ("quadratic", lambda x: x*x-1),
                                       ("mean", lambda x: 1.0), ("square-root", math.sqrt)])
def test_baseline_round_trip_and_schema(tmp_path, name, law):
    for part, xs in (("train", range(10)), ("valid", [1.75, 2.25, 7.75])):
        (tmp_path/part).write_text("x,y\n"+"".join(f"{x},{law(x)}\n" for x in xs))
    path = tmp_path/"model"
    data = model_cli.develop(Namespace(
        output=path, strategy="simple", training=tmp_path/"train", validation=tmp_path/"valid",
        x="x", y="y", **asdict(TrainingConfig(epochs=2)),
    ))
    assert data["model"] == name
    xs = np.array([[0.01], [3.6], [12.]])
    before = predict(name, data["state"], xs)
    checkpoint.save(path, data)
    saved = checkpoint.load(path)
    assert saved == data
    assert predict(name, saved["state"], xs) == before
    data["state"].update({"mean": False} if name == "mean" else {"scale": 0})
    write_signed(path, data)
    with pytest.raises(ValueError, match="checkpoint"):
        checkpoint.load(path)


@pytest.mark.parametrize("failure", ["fsync", "load", "link"])
def test_interrupted_save_has_no_partial_destination_or_temporary_file(tmp_path, neural, monkeypatch, failure):
    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(checkpoint if failure == "load" else checkpoint.os, failure, interrupt)
    with pytest.raises(KeyboardInterrupt):
        checkpoint.save(tmp_path/"file", neural)
    assert not list(tmp_path.iterdir())


def test_publish_does_not_replace_racing_writer_or_symlink(tmp_path, neural):
    target, alias = tmp_path/"original", tmp_path/"alias"
    target.write_bytes(b"existing contents")
    alias.symlink_to(target)
    for path in (target, alias):
        with pytest.raises(FileExistsError):
            checkpoint.save(path, neural)
    assert alias.is_symlink()
    assert target.read_bytes() == b"existing contents"
    assert set(tmp_path.iterdir()) == {target, alias}
