"""Stage 6 protocol checks use independent fixture seeds, not the research holdouts."""

import csv
import json
import math
from dataclasses import replace

import pytest

np = pytest.importorskip("numpy")

from ai_rd import stage6
from ai_rd.gradient_check import check_gradients
from ai_rd.lifecycle import TrainingConfig, load_checkpoint, train
from ai_rd.neural import Compact, NN001, Shallow
from ai_rd.training import normalize_pairs


@pytest.mark.parametrize("n", stage6.SIZES)
def test_independent_domains_and_counts(n):
    study = stage6.Study("sine_noisy", n, 202)
    training, validation, test, outside = [stage6.sample(study, p).rows for p in stage6.PARTS]
    assert [len(p.x) for p in (training, validation, test, outside)] == [
        n * 7 // 10, n * 15 // 100, n * 15 // 100, n * 15 // 100,
    ]
    combined = np.concatenate([p.x for p in (training, validation, test, outside)])
    assert np.unique(combined).size == combined.size
    for part in (validation, test):
        assert training.x.min() < part.x.min() < part.x.max() < training.x.max()
    assert outside.x.min() > training.x.max()
    assert outside.x.max() <= 2.5 * math.pi


@pytest.mark.parametrize("name,fn", [
    ("linear", lambda x: 1 + 2*x), ("quadratic", lambda x: x*x),
    ("sqrt", math.sqrt), ("sine", math.sin), ("cubic", lambda x: x*x*x), ("exp", math.exp),
])
def test_known_laws_and_repeatable_noise(name, fn):
    clean = stage6.Study(name, 1000, 202)
    noisy = replace(clean, case=name + "_noisy")
    for part in stage6.PARTS:
        sample = stage6.sample(clean, part)
        perturbed = stage6.sample(noisy, part)
        replay = stage6.sample(noisy, part)
        expected = [fn(float(x)) for x in sample.rows.x[:, 0]]
        np.testing.assert_allclose(sample.rows.y[:, 0], expected, rtol=1e-14, atol=1e-15)
        np.testing.assert_array_equal(perturbed.truth, sample.rows.y)
        np.testing.assert_array_equal(perturbed.rows.x, sample.rows.x)
        np.testing.assert_array_equal(replay.rows.y, perturbed.rows.y)
        assert not np.array_equal(perturbed.rows.y, sample.rows.y)
        assert not np.array_equal(stage6.sample(replace(noisy, data_seed=203), part).rows.x,
                                  sample.rows.x)


def test_random_controls_preserve_partition_boundaries():
    base = stage6.Study("sine", 1000, 204)
    for part in stage6.PARTS:
        signal = stage6.sample(base, part)
        shuffled = stage6.sample(replace(base, case="shuffled"), part)
        noise = stage6.sample(replace(base, case="noise"), part)
        assert shuffled.truth is None and noise.truth is None
        assert not np.array_equal(signal.rows.y, shuffled.rows.y)
        np.testing.assert_array_equal(np.sort(signal.rows.y[:, 0]), np.sort(shuffled.rows.y[:, 0]))
        np.testing.assert_array_equal(signal.rows.x, shuffled.rows.x)
        assert not np.array_equal(noise.rows.y, signal.rows.y)


@pytest.mark.parametrize("cls,count", [(Shallow, 13), (Compact, 97), (NN001, 321)])
def test_capacity_control_gradients_training_and_reload(cls, count, tmp_path):
    initial = cls.initialize(19)
    x = np.linspace(-1, 2, 7)[:, None]
    checks = check_gradients(initial, x, np.sin(x))
    assert sum(g.analytical.size for g in checks.values()) == count
    assert max(g.discrepancy for g in checks.values()) < 1e-5
    study = stage6.Study("quadratic_noisy", 100, 204)
    data = normalize_pairs(*(stage6.sample(study, p).rows for p in ("train", "validation")))
    path = tmp_path / "best.npz"
    result = train(data, initial_network=initial, config=TrainingConfig(epochs=5),
                   checkpoint_path=path)
    restored = load_checkpoint(path)
    assert type(result.network) is type(restored.network) is cls
    assert result.history[-1].train_loss < result.history[0].train_loss
    np.testing.assert_array_equal(result.network.forward(x).output, restored.network.forward(x).output)


def test_replay_and_isolation_of_development_and_test(monkeypatch):
    study = stage6.Study("quadratic", 100, 205)
    generate = stage6.sample

    def dev_only(s, part):
        assert part in ("train", "validation")
        return generate(s, part)

    monkeypatch.setattr(stage6, "sample", dev_only)
    panels = [stage6.develop(study) for _ in range(2)]
    assert panels[0].development == panels[1].development
    assert panels[0].reference == "quadratic"
    assert not panels[0].failures
    assert [f.model for f in panels[0].fits] == ["mean", "linear", "quadratic", "NN001"]

    def no_fit(*args, **kwargs):
        pytest.fail("refitting during independent evaluation")

    monkeypatch.setattr(stage6, "sample", generate)
    monkeypatch.setattr(stage6, "train", no_fit)
    monkeypatch.setattr(stage6, "fit", no_fit)
    rows = stage6.evaluate(panels[0])
    assert rows[2]["test_rmse"] < 1e-12
    assert rows[2]["extrapolation_rmse"] < 1e-12
    assert rows[3]["test_gap"] == rows[3]["test_rmse"] - rows[3]["train_rmse"]

    def altered(s, part):
        assert part in ("test", "extrapolation")
        point = generate(s, part)
        point.rows.y[:] = 12345
        return point

    monkeypatch.setattr(stage6, "sample", altered)
    for a, b in zip(rows, stage6.evaluate(panels[0]), strict=True):
        assert a["test_rmse"] != b["test_rmse"]
        for key in ("train_rmse", "validation_rmse", "best_epoch", "reference"):
            assert a[key] == b[key]


def test_entire_panel_is_frozen_before_scoring_and_failures_are_retained(tmp_path, monkeypatch):
    studies = [stage6.Study(case, 100, 206) for case in ("sine", "noise")]
    monkeypatch.setattr(stage6, "design", lambda: studies)
    folder = tmp_path / "panel"
    generate = stage6.sample
    events = []

    def traced(study, part):
        if part in ("test", "extrapolation"):
            assert (folder / "development.json").exists()
        events.append(part)
        return generate(study, part)

    def fail(*args, **kwargs):
        raise ValueError("injected failure")

    monkeypatch.setattr(stage6, "sample", traced)
    monkeypatch.setattr(stage6, "train", fail)
    stage6.run(folder)
    assert events == ["train", "validation"] * 2 + ["test", "extrapolation"] * 2
    assert len(json.loads((folder / "failures.json").read_text())) == 2
    with (folder / "results.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 8 and all(row["model"] != "NN001" for row in rows)


def test_summary_keeps_initialization_and_data_seed_variation_separate(tmp_path):
    common = dict(case="trial", n=100, data_seed=stage6.DATA_SEED, reference="mean")
    reference = dict(common, model="mean", test_rmse=2, extrapolation_rmse=3,
                     stop_reason="closed_form")
    rows = [reference]
    for seed, error in enumerate([1.0, 1.5, 3.0]):
        rows.append(dict(common, model="NN001", seed=seed, stop_reason="max_epochs",
                         parameters=321, test_rmse=error, validation_rmse=1, train_rmse=0.9,
                         test_gap=error-0.9, validation_gap=0.1, test_signal_rmse=None,
                         test_mae=0.9, test_r2=-1, extrapolation_rmse=4, fit_seconds=1,
                         best_epoch=5))
    rows.append(dict(rows[-1], data_seed=205, test_rmse=100))
    summary, = stage6.summarize(rows)
    assert summary["test_rmse"] == 1.5 and summary["runs"] == 3
    assert summary["test_rmse_sd"] == pytest.approx(np.std([1, 1.5, 3], ddof=1))
    assert summary["wins"] == 2
    assert summary["test_signal_rmse"] is None
    path = tmp_path / "summary.csv"
    stage6.write_summary(path, rows)
    assert len(path.read_text().splitlines()) == 2


def test_protocol_has_equal_update_budgets_and_explicit_data_repeats():
    studies = list(stage6.design())
    assert len(set(studies)) == len(studies) == 54
    for study in studies:
        config = stage6.configuration(study, 42)
        assert config.batch_size * 14 == study.n * 70 // 100
        if study.data_seed != stage6.DATA_SEED:
            assert study.n == 1000 and study.case in stage6.CAPACITY
