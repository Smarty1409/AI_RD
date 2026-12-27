import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from ai_rd.comparison import compare_csv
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
