"""FRIDAY comparative evaluation checks. All fixture data seeds are outside the study."""

import json
from dataclasses import asdict, replace

import pytest

np = pytest.importorskip("numpy")

from ai_rd import stage7 as study
from ai_rd import stage7_report as report
from ai_rd.lifecycle import TrainingConfig


def test_full_design_counts_seeds_and_architecture():
    trials = list(study.design())
    assert len(set(trials)) == 720
    assert sum(len(t.models) for t in trials) == 3384
    assert len({(t.source.data_seed, t.n) for t in trials}) == 8 * 3 * 12
    for t in trials:
        assert ("square-root" in t.models) == (t.law not in {"quadratic", "cubic"})
        assert t.source.data_seed > 7323
        assert study.configuration(t.source, 42).batch_size * 14 == t.n * 7 // 10


@pytest.mark.parametrize("law", study.LAWS)
def test_noise_levels_are_paired_but_replicates_are_distinct(law):
    t = study.Trial(law, 100, 0, 61)
    groups = []
    for part in ("train", "validation", "test", "extrapolation"):
        clean = study.observations(t, part)
        standard = study.observations(replace(t, level=1), part)
        high = study.observations(replace(t, level=3), part)
        repeat = study.observations(t, part)
        other = study.observations(replace(t, replicate=62), part)
        for p in (standard, high, repeat):
            np.testing.assert_array_equal(clean.x, p.x)
        np.testing.assert_array_equal(clean.y, repeat.y)
        np.testing.assert_allclose(high.y-clean.y, 3*(standard.y-clean.y), atol=1e-13)
        assert not np.array_equal(clean.x, other.x)
        groups.append(clean.x)
    assert np.unique(np.concatenate(groups)).size == 115
    assert groups[0].min() < groups[2].min() < groups[2].max() < groups[0].max()
    assert groups[0].max() < groups[3].min()


def test_economy_cost_and_parameter_ties_never_use_elapsed_time():
    errors = {"mean": 1.018, "linear": 1.012, "quadratic": 1.010, "NN001": 1.0}
    sizes = {"mean": 1, "linear": 2, "quadratic": 3, "NN001": 321}
    assert study.select(errors, sizes, 1) == {
        "simple": "quadratic", "economy": "mean", "validation": "NN001"}
    assert study.select(dict(errors, mean=1.03), sizes, 1)["economy"] == "linear"
    assert study.select(dict(errors, NN001=0.9), sizes, 1)["economy"] == "NN001"
    tied = dict(errors, linear=1e-15, quadratic=0)
    assert set(study.select(tied, sizes, 1).values()) == {"linear"}
    with pytest.raises(ValueError):
        study.select(dict(errors, mean=np.nan), sizes, 1)


def test_no_test_generation_during_fitting_or_selection(monkeypatch):
    trial = study.Trial("sine", 100, 1, 61)
    original = study.observations
    calls = []

    def restricted(t, part):
        assert part in ("train", "validation")
        calls.append(part)
        return original(t, part)

    monkeypatch.setattr(study, "observations", restricted)
    monkeypatch.setattr(study, "configuration", lambda *a: TrainingConfig(epochs=3))
    run = study.develop(trial)
    assert calls == ["train", "validation"] and not run["errors"]
    assert run["models"]["NN001"]["parameters"] == 321
    repeat = study.develop(trial)
    for name in trial.models:
        for key in ("state", "train_rmse", "validation_rmse"):
            assert run["models"][name][key] == repeat["models"][name][key]
    locked = json.dumps(run)

    def forbidden(*args):
        pytest.fail("refitting or selection after freeze")

    monkeypatch.setattr(study, "_fit", forbidden)
    monkeypatch.setattr(study, "select", forbidden)
    before, choices = report.score(run)

    def corrupt(t, part):
        assert part in ("test", "extrapolation")
        rows = original(t, part)
        rows.y[:] += 100
        return rows

    monkeypatch.setattr(report, "observations", corrupt)
    after, changed = report.score(run)
    assert json.dumps(run) == locked
    assert [r["choice"] for r in choices] == [r["choice"] for r in changed]
    for a, b in zip(before, after, strict=True):
        assert a["test_rmse"] != b["test_rmse"]
        assert a["validation_rmse"] == b["validation_rmse"]


def test_missing_or_altered_ledger_cannot_be_scored(tmp_path, monkeypatch):
    tiny = [study.Trial("linear", 100, 0, 63)]
    monkeypatch.setattr(study, "design", lambda: tiny)
    monkeypatch.setattr(report, "design", lambda: tiny)
    monkeypatch.setattr(study, "configuration", lambda *a: TrainingConfig(epochs=2))
    folder = tmp_path / "study"
    study.freeze(folder)
    assert report.frozen_runs(folder)[0]["trial"] == asdict(tiny[0])
    (folder / "development.jsonl").write_text("")
    with pytest.raises(ValueError, match="ledger changed"):
        report.frozen_runs(folder)
    (folder / "frozen.sha256").write_text(study._digest(folder / "development.jsonl"))
    with pytest.raises(ValueError, match="incomplete"):
        report.frozen_runs(folder)


def test_paired_intervals_are_across_datasets():
    indices = np.array([[0, 0], [0, 1], [1, 0], [1, 1]])
    stats = report.stats([1., 3.], indices)
    assert stats["median"] == stats["mean"] == 2
    assert stats["sd"] == pytest.approx(2**0.5)
    assert stats["lo95"] == pytest.approx(1.075)
    assert stats["hi95"] == pytest.approx(2.925)
    with pytest.raises(ValueError):
        report.stats([1., 3., 5.], indices)


def test_summary_pairs_identical_replicates_and_keeps_shared_draws_together():
    fits, decisions = [], []
    for replicate in study.REPLICATES:
        for level in (1, 3):
            key = dict(law="linear", n=100, level=level, replicate=replicate)
            row = dict(key, model="NN001", parameters=321)
            row.update({k: float(replicate) for k in report.METRICS})
            fits.append(row)
            decisions.append(dict(key, regime="test", policy="simple",
                                  rmse=replicate+2, exact=int(level == 1), within_2pct=1,
                                  normalized_regret=0.2, neural=0, parameters=2, fit_seconds=0.1))
    _, paired, policies = report.summaries(fits[::-1], decisions)
    assert all(r["mean"] == r["lo95"] == r["hi95"] == 2 for r in paired)
    accuracy = next(p for p in policies if p["metric"] == "exact")
    assert accuracy["blocks"] == 12 and accuracy["trials"] == 24
    assert accuracy["lo95"] == accuracy["hi95"] == 0.5
