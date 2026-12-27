"""NN-001 Stage 5: independently replay epochs, isolate splits and interrupt saves."""

import json
import math
from dataclasses import replace
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from ai_rd import lifecycle
from ai_rd.analysis import load_pairs, split_indices
from ai_rd.lifecycle import TrainingConfig, load_checkpoint, train
from ai_rd.neural import NN001
from ai_rd.optimization import mini_batch_pass
from ai_rd.training import Pairs, Standardizer, TrainingData, prepare_training


@pytest.fixture
def pendulum():
    path = Path(__file__).resolve().parents[1] / "examples" / "pendulum.csv"
    return prepare_training(*load_pairs(path, "length_m", "period_s"))


def assert_same_network(a, b):
    for name, param in vars(a).items():
        np.testing.assert_array_equal(param, getattr(b, name))
        assert not np.shares_memory(param, getattr(b, name))


def scalar_loss(net, rows):
    predictions = net.forward(rows.x).output[:, 0].tolist()
    targets = rows.y[:, 0].tolist()
    return math.fsum((p - y) ** 2 for p, y in zip(predictions, targets, strict=True)) / len(targets)


def test_replay_each_epoch_and_restore_best_instead_of_last(pendulum, tmp_path):
    path = tmp_path / "local" / "best.npz"
    config = TrainingConfig(epochs=400, patience=20, min_delta=0, batch_size=4)
    result = train(pendulum, config=config, checkpoint_path=path)
    assert result.stop_reason == "early_stopping"
    assert result.best_epoch == 13
    assert result.history[-1].epoch == result.best_epoch + config.patience
    assert result.best.validation_loss < result.history[-1].validation_loss
    assert result.best.train_loss > result.history[-1].train_loss
    net = NN001.initialize(config.initial_seed)
    for epoch, entry in enumerate(result.history):
        if epoch:
            net = mini_batch_pass(
                net, pendulum.train.x, pendulum.train.y, batch_size=4, seed=41 + epoch
            ).network
        assert entry.epoch == epoch
        assert entry.train_loss == pytest.approx(scalar_loss(net, pendulum.train), rel=1e-13)
        assert entry.validation_loss == pytest.approx(scalar_loss(net, pendulum.validation), rel=1e-13)
        if epoch == result.best_epoch:
            assert_same_network(net, result.network)

    loaded = load_checkpoint(path)
    assert_same_network(loaded.network, result.network)
    assert loaded.best == result.best
    assert loaded.history == result.history
    assert loaded.config == config
    assert loaded.stop_reason == result.stop_reason
    assert loaded.provenance == result.provenance
    assert loaded.x_scaler == pendulum.x_scaler and loaded.y_scaler == pendulum.y_scaler
    np.testing.assert_array_equal(
        loaded.network.forward(pendulum.validation.x).output,
        result.network.forward(pendulum.validation.x).output,
    )


def test_fixed_budget_convergence_and_reproducibility():
    xs = np.linspace(-1, 1, 400)
    data = prepare_training(xs, xs**2, seed=17)
    config = TrainingConfig(epochs=100, batch_size=16, learning_rate=0.02,
                            patience=101, initial_seed=7, shuffle_seed=73)
    a = train(data, config=config)
    b = train(data, config=config)
    assert a.stop_reason == "max_epochs"
    assert len(a.history) == 101
    assert a.best.train_loss < 0.1 * a.history[0].train_loss
    assert a.best.validation_loss < 0.1 * a.history[0].validation_loss
    assert a.history == b.history and a.provenance == b.provenance
    assert a.provenance["split_seed"] == 17
    assert a.provenance["train_rows"] == 280
    assert a.provenance["validation_rows"] == 60
    assert_same_network(a.network, b.network)
    other = train(data, config=replace(config, epochs=1, shuffle_seed=19))
    assert other.history[0] == a.history[0] and other.history[1] != a.history[1]


def test_epoch_limit_also_restores_best_and_records_complete_history(pendulum, tmp_path):
    path = tmp_path / "run.npz"
    config = TrainingConfig(epochs=20, patience=25, batch_size=4)
    result = train(pendulum, config=config, checkpoint_path=path)
    loaded = load_checkpoint(path)
    assert loaded.stop_reason == "max_epochs"
    assert loaded.best_epoch < config.epochs
    assert len(loaded.history) == config.epochs + 1
    assert loaded.best == min(loaded.history, key=lambda row: row.validation_loss)
    assert_same_network(result.network, loaded.network)


@pytest.mark.parametrize("fault", ["history", "weights", "scaler", "best_epoch"])
def test_corrupt_checkpoint_is_rejected(pendulum, tmp_path, fault):
    path = tmp_path / "good.npz"
    train(pendulum, config=TrainingConfig(epochs=2), checkpoint_path=path)
    with np.load(path, allow_pickle=False) as archive:
        values = dict(archive)
    meta = json.loads(values["metadata"].item())
    if fault == "history":
        values["history"][1, 2] = np.nan
    elif fault == "weights":
        values["w1"][0, 0] = np.inf
    elif fault == "scaler":
        meta["y_scaler"]["scale"] = 0
    else:
        meta["best_epoch"] = 99
    values["metadata"] = json.dumps(meta)
    damaged = tmp_path / "damaged.npz"
    np.savez(damaged, **values)
    with pytest.raises(ValueError):
        load_checkpoint(damaged)


def bias_only():
    # With zero weights and hidden activations, only the output bias changes.
    net = NN001.initialize()
    for param in vars(net).values():
        param.fill(0)
    identity = Standardizer(0.0, 1.0, 0.0)
    rows = Pairs(np.array([[-1.0], [1.0]]), np.ones((2, 1)))
    validation = Pairs(np.array([[0.0]]), np.ones((1, 1)))
    return net, TrainingData(rows, validation, identity, identity)


def test_delta_controls_patience_without_discarding_best_weights():
    # At rate 1/4, the error halves and MSE quarters every epoch.
    net, data = bias_only()
    config = TrainingConfig(epochs=10, patience=2, learning_rate=0.25, min_delta=0.75)
    result = train(data, config=config, initial_network=net)
    # Equal to the threshold at epoch 1. Cumulative gain exceeds it at epoch
    # 2, then epochs 3 and 4 both improve without resetting patience.
    assert result.stop_reason == "early_stopping"
    assert [e.validation_loss for e in result.history] == [0.25**i for i in range(5)]
    assert result.best_epoch == 4
    assert result.network.b3.item() == 0.9375
    assert net.b3.item() == 0


@pytest.mark.parametrize("target", [0.0, -1.0])
def test_baseline_is_restored_when_validation_worsens(target):
    net, data = bias_only()
    data.validation.y.fill(target)
    result = train(data, config=TrainingConfig(patience=3), initial_network=net)
    assert result.best_epoch == 0 and len(result.history) == 4
    assert result.stop_reason == "early_stopping"
    assert_same_network(net, result.network)


def test_plateau_keeps_first_minimum():
    net, data = bias_only()
    data.train.y.fill(0)
    result = train(data, config=TrainingConfig(patience=1, min_delta=0), initial_network=net)
    assert result.best_epoch == 0 and len(result.history) == 2
    assert result.stop_reason == "early_stopping"


def test_gradient_calls_include_only_training_rows(monkeypatch):
    xs = list(range(100))
    _, _, test = split_indices(xs, 42)

    class GuardedTargets(list):
        def __getitem__(self, i):
            assert i not in test, "accessed a test label"
            return super().__getitem__(i)

        def __iter__(self):
            raise AssertionError("scanned the entire dataset")

    data = prepare_training(xs, GuardedTargets(v**2 for v in xs))
    allowed = sorted(zip(data.train.x[:, 0], data.train.y[:, 0]))
    seen = []
    original = NN001.loss_and_gradients

    def trace(self, x, y):
        seen.extend(zip(x[:, 0], y[:, 0]))
        return original(self, x, y)

    monkeypatch.setattr(NN001, "loss_and_gradients", trace)
    config = TrainingConfig(epochs=3, batch_size=13)
    a = train(data, config=config)
    assert len(seen) == len(allowed) * config.epochs
    for i in range(0, len(seen), len(allowed)):
        assert sorted(seen[i:i + len(allowed)]) == allowed

    # Changing test observations while keeping their input ranks cannot
    # affect the history, selected checkpoint or development fingerprints.
    changed = [v**2 for v in xs]
    for i in test:
        xs[i] += 0.25
        changed[i] = math.nan
    b = train(prepare_training(xs, changed), config=config)
    assert a.history == b.history and a.provenance == b.provenance
    assert_same_network(a.network, b.network)


def test_changing_validation_labels_affects_selection_only(pendulum):
    config = TrainingConfig(epochs=10, patience=11)
    other = replace(pendulum, validation=Pairs(pendulum.validation.x, -pendulum.validation.y))
    first, second = train(pendulum, config=config), train(other, config=config)
    assert [e.train_loss for e in first.history] == [e.train_loss for e in second.history]
    assert first.best_epoch != second.best_epoch
    assert first.provenance["validation_sha256"] != second.provenance["validation_sha256"]
    with pytest.raises(ValueError, match="overlap"):
        train(replace(pendulum, validation=pendulum.train), config=config)


@pytest.mark.parametrize("failure", [KeyboardInterrupt, ValueError])
def test_abort_retains_original_and_last_good_checkpoint(tmp_path, monkeypatch, failure):
    net, data = bias_only()
    path = tmp_path / "best.npz"
    config = TrainingConfig(learning_rate=0.25)
    step = lifecycle.mini_batch_pass

    def fail_on_third_pass(network, *args, **kwargs):
        if kwargs["seed"] == config.shuffle_seed + 2:
            raise failure("interrupted pass")
        return step(network, *args, **kwargs)

    monkeypatch.setattr(lifecycle, "mini_batch_pass", fail_on_third_pass)
    with pytest.raises(failure, match="interrupted pass"):
        train(data, config=config, initial_network=net, checkpoint_path=path)
    assert_same_network(net, bias_only()[0])
    saved = load_checkpoint(path)
    assert saved.stop_reason == "checkpoint"
    assert saved.best_epoch == 2 and saved.network.b3.item() == 0.75


def test_interrupted_write_preserves_previous_archive(tmp_path, monkeypatch):
    net, data = bias_only()
    path = tmp_path / "best.npz"
    save = np.savez

    def interrupt(file, **kwargs):
        if path.exists():
            file.write(b"partial archive")
            raise KeyboardInterrupt
        save(file, **kwargs)

    monkeypatch.setattr(np, "savez", interrupt)
    with pytest.raises(KeyboardInterrupt):
        train(data, initial_network=net, checkpoint_path=path)
    assert list(tmp_path.iterdir()) == [path]
    saved = load_checkpoint(path)
    assert saved.best_epoch == 0
    assert_same_network(net, saved.network)
    with pytest.raises(FileExistsError):
        train(data, checkpoint_path=path)


@pytest.mark.parametrize("fault", ["loss", "gradient", "parameter", "validation"])
def test_invalid_epoch_fails_without_mutating_source(pendulum, monkeypatch, fault):
    net = NN001.initialize(7)
    original = NN001.loss_and_gradients

    def faulty(self, x, y):
        loss, gradients = original(self, x, y)
        if fault == "gradient":
            gradients["b2"][0, 0] = np.inf
        elif fault == "loss":
            loss = math.nan
        return loss, gradients

    if fault == "parameter":
        net.b1[0, 0] = np.inf
    if fault == "validation":
        pendulum = replace(pendulum, validation=Pairs(pendulum.validation.x, np.full((2, 1), np.nan)))
    monkeypatch.setattr(NN001, "loss_and_gradients", faulty)
    before = {name: p.copy() for name, p in vars(net).items()}
    with pytest.raises(ValueError, match="finite"):
        train(pendulum, initial_network=net, config=TrainingConfig(epochs=2))
    for name, param in vars(net).items():
        np.testing.assert_array_equal(param, before[name])


@pytest.mark.parametrize(
    ("field", "value"),
    [("epochs", 0), ("epochs", 1.5), ("patience", -1), ("patience", 0), ("batch_size", True),
     ("learning_rate", 0), ("learning_rate", math.inf), ("min_delta", -1), ("min_delta", math.nan),
     ("shuffle_seed", -1), ("initial_seed", 1.5)],
)
def test_invalid_configuration(field, value):
    with pytest.raises(ValueError, match=field):
        TrainingConfig(**{field: value})
