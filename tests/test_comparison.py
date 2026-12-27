import json
import math
import random
import subprocess
import sys
from pathlib import Path

import pytest

from ai_rd import comparison
from ai_rd.comparison import _score, _split, compare_csv
from ai_rd.regression import fit


def write_pairs(path, pairs):
    path.write_text("x,y\n" + "".join(f"{x},{y}\n" for x, y in pairs), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("family", "relation"),
    [
        ("linear", lambda x: 7 - 0.1 * x),
        ("quadratic", lambda x: 3 * x**2 - x + 2),
        ("square-root", lambda x: 9 * math.sqrt(x) - 3),
    ],
)
def test_selection_and_unseen_predictions(tmp_path, family, relation):
    path = write_pairs(tmp_path / "law.csv", ((i, relation(i)) for i in range(200)))
    report = compare_csv(path, "x", "y", predict=214.5)
    assert (report.training_rows, report.validation_rows, len(report.held_out)) == (140, 30, 30)
    assert set(report.validation) == {"linear", "quadratic", "square-root"}
    assert report.model.family == family
    assert report.test.rmse < 1e-9
    assert report.test.r2 == pytest.approx(1)
    assert report.prediction.extrapolation
    assert report.prediction.predicted == pytest.approx(relation(214.5))
    for p in report.held_out:
        assert p.predicted == pytest.approx(relation(p.x), abs=1e-9)


def test_repeated_inputs_and_test_targets_are_isolated(tmp_path):
    rows = [(i, i**2) for i in range(100) for _ in range(2)]
    path = write_pairs(tmp_path / "repeats.csv", rows)
    before = compare_csv(path, "x", "y", seed=7)
    assert compare_csv(path, "x", "y", seed=7) == before
    held_out = {p.x for p in before.held_out}
    assert len(held_out) == 15
    assert len(before.held_out) == 30
    assert {p.x for p in compare_csv(path, "x", "y", seed=8).held_out} != held_out

    # Replace only test targets. Neither fitting nor selection can see the change.
    changed = [(x, y + 50 if x in held_out else y) for x, y in reversed(rows)]
    after = compare_csv(write_pairs(path, changed), "x", "y", seed=7)
    assert after.model == before.model
    assert after.validation == before.validation
    assert after.test.mae == pytest.approx(50)
    assert after.test.rmse == pytest.approx(50)
    assert after.test.r2 < 1


def test_validation_decides_even_when_test_favors_a_different_model(tmp_path):
    # For inputs 1..10 and seed 42, validation gets 3 and 9, test gets 4 and 8.
    train = [1, 2, 5, 6, 7, 10]
    line = fit("linear", train, [x**2 for x in train])
    xs = range(1, 11)
    path = write_pairs(
        tmp_path / "conflict.csv",
        ((x, line.predict(x) if x in (4, 8) else x**2) for x in xs),
    )
    quadratic = compare_csv(path, "x", "y")
    assert quadratic.model.family == "quadratic"
    assert quadratic.test.rmse > 1
    # Changing only validation labels selects the original, training-only line.
    write_pairs(path, ((x, x**2 if x in train else line.predict(x)) for x in xs))
    linear = compare_csv(path, "x", "y")
    assert linear.model == line
    assert linear.test.rmse == pytest.approx(0, abs=1e-12)


def test_negative_inputs_skip_only_square_root(tmp_path):
    path = write_pairs(tmp_path / "signed.csv", ((i, i**2) for i in range(-10, 10)))
    result = compare_csv(path, "x", "y", predict=0)
    assert result.model.family == "quadratic"
    assert "negative" in result.skipped["square-root"]
    assert set(result.validation) == {"linear", "quadratic"}
    assert not result.prediction.extrapolation
    assert result.prediction.predicted == pytest.approx(0, abs=1e-12)


def test_constant_target_and_smallest_supported_split(tmp_path):
    path = write_pairs(tmp_path / "flat.csv", ((i, 9) for i in range(5)))
    result = compare_csv(path, "x", "y")
    assert result.model.family == "linear"
    assert result.test.r2 is None
    assert result.test.rmse == 0
    assert all(scores.r2 is None for scores in result.validation.values())


def test_r2_uses_variance_even_if_target_mean_rounds_to_one_observation():
    scores = _score([1e16, 1e16 + 2], [1e16, 1e16])
    assert scores.r2 == pytest.approx(-1)


def test_finite_scores_with_overflowing_sum_of_squares():
    scores = _score([1e308, -1e308] * 3, [0.0] * 6)
    assert scores.mae == scores.rmse == 1e308
    assert scores.r2 == pytest.approx(0)


def test_single_overflowing_residual_with_representable_aggregate_errors():
    scores = _score([1e308, 0, 0, 0], [-1e308, 0, 0, 0])
    assert scores.mae == 5e307
    assert scores.rmse == 1e308
    assert scores.r2 == pytest.approx(1 - 16 / 3)
    with pytest.raises(ValueError, match="rescale"):
        _score([1e308], [-1e308])


def test_unrepresentable_r2_does_not_prevent_ranking_by_rmse(tmp_path):
    xs = list(range(21))
    ys = [2 * x + 3 for x in xs]
    for j, i in enumerate(_split(xs, 42)[1]):
        ys[i] = j * 1e-190
    path = write_pairs(tmp_path / "tiny.csv", zip(xs, ys))
    report = compare_csv(path, "x", "y")
    assert len(report.validation) == 3
    assert all(s.r2 is None and math.isfinite(s.rmse) for s in report.validation.values())


def test_large_finite_targets_do_not_overflow_regression(tmp_path):
    path = write_pairs(tmp_path / "large.csv", ((x, (x - 10) * 1e307) for x in range(21)))
    report = compare_csv(path, "x", "y", predict=14.5)
    assert report.model.family == "linear"
    assert report.prediction.predicted == pytest.approx(4.5e307)
    assert report.test.r2 == pytest.approx(1)


@pytest.mark.parametrize("seed", [0, 7, 42, 1234])
def test_all_partitions_are_disjoint_and_ignore_row_order(seed):
    xs = [float(i) for i in range(37) for _ in range(1 + i % 4)]
    parts = _split(xs, seed)
    assert sorted(i for part in parts for i in part) == list(range(len(xs)))
    groups = [{xs[i] for i in part} for part in parts]
    assert all(groups) and sum(map(len, groups)) == len(set(xs))
    reverse = xs[::-1]
    assert groups == [{reverse[i] for i in part} for part in _split(reverse, seed)]


def test_only_training_rows_reach_each_fit(tmp_path, monkeypatch):
    xs = [float(i) for i in range(40) for _ in range(2)]
    ys = [v * v + i % 2 for i, v in enumerate(xs)]
    train, validation, test = _split(xs, 7)
    calls = []

    def trace(family, inputs, targets):
        calls.append(family)
        assert inputs == [xs[i] for i in train]
        assert targets == [ys[i] for i in train]
        return fit(family, inputs, targets)

    monkeypatch.setattr(comparison, "fit", trace)
    path = write_pairs(tmp_path / "paired.csv", zip(xs, ys))
    result = compare_csv(path, "x", "y", seed=7)
    assert sorted(calls) == ["linear", "quadratic", "square-root"]
    assert result.validation_rows == len(validation)
    assert [(p.x, p.actual) for p in result.held_out] == [(xs[i], ys[i]) for i in test]


def test_prediction_argument_rejects_silent_underflow(tmp_path):
    path = write_pairs(tmp_path / "pairs.csv", ((x, x) for x in range(10)))
    result = subprocess.run(
        [sys.executable, "-m", "ai_rd", "compare", path, "--x", "x", "--y", "y",
         "--predict", "-1e-999"],
        text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 2
    assert "underflow" in result.stderr
    assert not result.stdout


def test_noisy_quadratic_and_out_of_family_extrapolation(tmp_path):
    xs = [4 * i / 79 for i in range(80)]
    rng = random.Random(3042)
    noisy = ((x, 2 + x - 0.5 * x**2 + rng.gauss(0, 0.25)) for x in xs)
    path = write_pairs(tmp_path / "noisy.csv", noisy)
    result = compare_csv(path, "x", "y")
    assert result.model.family == "quadratic"
    assert 0 < result.test.rmse < 0.5

    # Good scores within [0, 4] do not guarantee extrapolation accuracy.
    path = write_pairs(tmp_path / "exponential.csv", ((x, math.exp(x)) for x in xs))
    result = compare_csv(path, "x", "y", predict=6)
    assert result.test.r2 > 0.95
    assert result.prediction.extrapolation
    assert result.prediction.predicted < math.exp(6) / 2


def test_comparison_cli_preserves_json_and_reports_extrapolation():
    path = Path(__file__).resolve().parents[1] / "examples" / "pendulum.csv"
    cmd = [
        sys.executable, "-m", "ai_rd", "compare", path, "--x", "length_m",
        "--y", "period_s", "--predict", "1.2", "--seed", "42",
    ]
    result = subprocess.run(cmd, text=True, capture_output=True, timeout=10, check=True)
    assert "Selected: square-root" in result.stdout
    assert "Held-out test" in result.stdout
    assert "extrapolation" in result.stdout
    machine = subprocess.run(
        [*cmd, "--json", "--verbose"], text=True, capture_output=True, timeout=10, check=True
    )
    report = json.loads(machine.stdout)
    assert "square-root" in machine.stderr
    assert report["prediction"]["extrapolation"]
    assert report["seed"] == 42
    assert report["test"]["mae"] == pytest.approx(0.0036204818)
    assert report["test"]["rmse"] == pytest.approx(0.0043041747)
    assert report["test"]["r2"] == pytest.approx(0.9997259479)
    assert len(report["held_out"]) == 2


def test_insufficient_unique_inputs_give_clean_cli_error(tmp_path):
    path = write_pairs(tmp_path / "small.csv", [(1, 1), (1, 3), (2, 4), (3, 3), (4, 5)])
    result = subprocess.run(
        [sys.executable, "-m", "ai_rd", "compare", path, "--x", "x", "--y", "y", "--json"],
        text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 1
    assert "5 distinct" in result.stderr
    assert "Traceback" not in result.stderr
    assert not result.stdout
