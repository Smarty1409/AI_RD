"""End-to-end FRIDAY workflows, including separate processes for loading and inference."""

import json
import math
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from ai_rd import candidates, checkpoint, model_cli, stage7
from ai_rd.analysis import load_pairs
from ai_rd.lifecycle import TrainingConfig, train
from ai_rd.training import Pairs, normalize_pairs

ROOT = Path(__file__).resolve().parents[1]
TRAIN, VALIDATION, TEST = (ROOT / "examples" / f"sine-{p}.csv" for p in ("train", "validation", "test"))
DEVELOP = (TRAIN, "--validation", VALIDATION, "--x", "radians", "--y", "signal")


def cli(*args, status=0, bare=False):
    cmd = [sys.executable, "-W", "error"]
    if bare:
        cmd.append("-S")
    result = subprocess.run(
        [*cmd, "-m", "ai_rd", *map(str, args)], capture_output=True, text=True, timeout=20,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    assert result.returncode == status, (result.stderr, result.stdout)
    assert "Traceback" not in result.stderr
    if status:
        assert result.stderr and not result.stdout
    return result


def write(path, xs, function):
    path.write_text("x,y\n" + "".join(f"{x},{function(x)}\n" for x in xs))
    return path


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    path = tmp_path_factory.mktemp("models") / "new folder" / "neural model.json"
    result = cli("train", *DEVELOP, "--output", path, "--json", "--verbose")
    assert "Fitting NN-001" in result.stderr
    report = json.loads(result.stdout)
    assert report["model"] == "NN-001"
    assert (report["training_rows"], report["validation_rows"]) == (70, 15)
    assert "test" not in report and report["candidates"]["NN-001"]["parameters"] == 321
    return path


def test_exact_predictions_against_independent_in_memory_training(trained):
    def read(path):
        return Pairs(*(np.array(a)[:, None] for a in load_pairs(path, "radians", "signal")))

    data = normalize_pairs(read(TRAIN), read(VALIDATION))
    config = stage7.configuration(stage7.Study("sine", 100), 42)
    direct = train(data, config=config)
    saved = checkpoint.load(trained)
    assert saved["config"] == asdict(config)
    assert saved["state"]["x"] == asdict(direct.x_scaler)
    assert saved["state"]["y"] == asdict(direct.y_scaler)
    assert saved["candidates"]["NN001"]["best_epoch"] == direct.best_epoch
    for name, array in vars(direct.network).items():
        np.testing.assert_array_equal(saved["state"]["weights"][name], array)
    for values in ([1.57], [-1, 0, 1.23456, 6.28, 7.1]):
        pred = direct.network.forward(direct.x_scaler.transform(values)).output
        expected = direct.y_scaler.inverse(pred)[:, 0]
        report = json.loads(cli("predict", trained, *values, "--json").stdout)
        actual = [r["predicted"] for r in report["predictions"]]
        assert np.asarray(actual).tobytes() == expected.tobytes()
        assert [p["extrapolation"] for p in report["predictions"]] == [
            not 0 <= x <= math.tau for x in values
        ]
    assert "extrapolation" in cli("predict", trained, 7).stdout


def test_evaluate_has_no_fit_or_selection_and_cannot_mutate(trained, tmp_path, monkeypatch):
    before = trained.read_bytes()
    actual = json.loads(cli("evaluate", trained, TEST, "--json").stdout)["test"]
    assert (actual["rows"], actual["interpolation"]["rows"], actual["extrapolation"]["rows"]) == (20, 15, 5)
    assert actual["interpolation"]["rmse"] < actual["extrapolation"]["rmse"]
    xs, ys = load_pairs(TEST, "radians", "signal")
    predictions = json.loads(cli("predict", trained, *xs, "--json").stdout)["predictions"]
    errors = np.array(ys) - [row["predicted"] for row in predictions]
    assert actual["mae"] == pytest.approx(abs(errors).mean())
    assert actual["rmse"] == pytest.approx(np.mean(errors**2)**0.5)
    assert actual["r2"] == pytest.approx(1 - np.mean(errors**2)/np.var(ys))

    def forbidden(*args, **kwargs):
        pytest.fail("inference attempted to fit, select, normalize from new data or save")

    for module, name in [(model_cli, "select"), (model_cli, "fit_candidate"), (checkpoint, "save"),
                         (candidates, "train"), (candidates, "normalize_pairs")]:
        monkeypatch.setattr(module, name, forbidden)
    altered = tmp_path / "different.csv"
    altered.write_text("radians,signal\n0.123,1000\n")
    args = type("Args", (), dict(command="evaluate", model=trained, test=altered))
    new = model_cli.run(args)["test"]
    assert new["rmse"] > 999 and new["r2"] is None
    assert "extrapolation" not in new
    assert trained.read_bytes() == before


@pytest.mark.parametrize("strategy", ["validation", "economy", "simple"])
def test_select_uses_stage7_rule_and_persists_only_winner(tmp_path, strategy):
    path = tmp_path / "chosen"
    out = cli("select", *DEVELOP, "--strategy", strategy, "--output", path, "--json")
    report = json.loads(out.stdout)
    data = checkpoint.load(path)
    scores = data["candidates"]
    assert set(scores) == {"NN001", "mean", "linear", "quadratic", "square-root"}
    assert report["strategy"] == strategy
    assert "state" not in report and "test" not in report and not report["skipped"]
    assert all("state" not in entry for entry in scores.values())
    scale = np.std(load_pairs(TRAIN, "radians", "signal")[1])
    expected = stage7.select({k: v["validation"]["rmse"] for k,v in scores.items()},
                             {k: v["parameters"] for k,v in scores.items()}, scale)
    assert data["model"] == expected[strategy]
    assert (report["model"] == "NN-001") == (strategy != "simple")
    assert "test (20 rows)" in cli("evaluate", path, TEST).stdout


@pytest.mark.parametrize("family,law", [
    ("linear", lambda x: 2*x+1), ("quadratic", lambda x: 3*x*x+2),
    ("square-root", math.sqrt), ("mean", lambda x: 8.0),
])
def test_selected_closed_form_predictions_and_domain(tmp_path, family, law):
    train_csv = write(tmp_path/"train", range(16), law)
    val_csv = write(tmp_path/"valid", [0.5, 2.5, 5.5, 9.5, 14.5], law)
    output = tmp_path/"saved"
    result = cli("select", train_csv, "--validation", val_csv, "--x", "x", "--y", "y",
                 "--epochs", 2, "--output", output)
    assert f"Saved {family} (validation)" in result.stdout
    values = [0.25, 10.25, 22]
    reports = json.loads(cli("predict", output, *values, "--json").stdout)
    assert [p["predicted"] for p in reports["predictions"]] == pytest.approx(list(map(law, values)))
    if family == "square-root":
        test = write(tmp_path/"test", [-1, 5.25], lambda x: 1)
        for cmd in [("predict", output, -1), ("evaluate", output, test)]:
            assert "nonnegative" in cli(*cmd, "--json", status=1).stderr


def test_signed_domain_and_insufficient_quadratic_inputs(tmp_path):
    a = write(tmp_path/"a", [-1, 2, 2], lambda x:x)
    b = write(tmp_path/"b", [0, 3], lambda x:x)
    result = cli("select", a, "--validation", b, "--x", "x", "--y", "y",
                 "--epochs", 3, "--output", tmp_path/"out", "--json")
    report = json.loads(result.stdout)
    assert set(report["skipped"]) == {"square-root", "quadratic"}
    assert report["model"] == "linear"


def test_reproducible_overrides_and_early_stopping(tmp_path):
    args = ("train", *DEVELOP, "--epochs", 10, "--patience", 2, "--min-delta", 100,
            "--initial-seed", 77, "--shuffle-seed", 99, "--learning-rate", 0.01,
            "--batch-size", 32)
    a, b = tmp_path/"a", tmp_path/"b"
    assert "early_stopping" in cli(*args, "--output", a).stdout
    cli(*args, "--output", b)
    assert a.read_bytes() == b.read_bytes()
    data = checkpoint.load(a)
    assert data["config"] == asdict(TrainingConfig(10, 32, 0.01, 2, 100, 77, 99))
    assert data["candidates"]["NN001"]["epochs"] == 2
    assert "already exists" in cli(*args, "--output", a, status=1).stderr
    assert a.read_bytes() == b.read_bytes()


@pytest.mark.parametrize("part", ["training", "validation"])
def test_rejects_seen_inputs_even_with_changed_labels(trained, part, tmp_path):
    x = "-0.0" if part == "training" else VALIDATION.read_text().splitlines()[1].split(",")[0]
    path = tmp_path/"reused"
    path.write_text(f"radians,signal\n0.1234,9\n{x},999\n")
    result = cli("evaluate", trained, path, "--json", status=1)
    assert part in result.stderr and "overlap" in result.stderr


def test_development_cannot_accept_test_and_rejects_validation_overlap(tmp_path):
    out = tmp_path/"model"
    for command in ("train", "select"):
        cli(command, *DEVELOP, "--test", TEST, "--output", out, status=2)
        result = cli(command, TRAIN, "--validation", TRAIN, "--x", "radians", "--y", "signal",
                     "--output", out, "--json", status=1)
        assert "overlap" in result.stderr
    assert not out.exists()


@pytest.mark.parametrize("flag,value", [("--epochs", 0), ("--initial-seed", -1), ("--batch-size", 0),
                                         ("--learning-rate", "nan"), ("--learning-rate", "1e300"),
                                         ("--patience", 0), ("--min-delta", -0.1)])
def test_invalid_config_or_failed_training_leaves_no_file(tmp_path, flag, value):
    path = tmp_path/"failed"
    cli("train", *DEVELOP, "--output", path, flag, value, "--json", status=1)
    assert not path.exists()


def test_invalid_prediction_bad_csv_and_broken_files(trained, tmp_path):
    for x in ("inf", "NaN"):
        assert "finite" in cli("predict", trained, x, "--json", status=1).stderr
    cli("predict", trained, "1e-999", status=2)
    data = tmp_path/"bad"
    data.write_text("radians,signal\n0.54321,private-cell\n")
    failure = cli("evaluate", trained, data, "--json", status=1)
    assert "line 2" in failure.stderr and "private-cell" not in failure.stderr
    for command in [("predict", data, 1), ("evaluate", data, TEST)]:
        assert "checkpoint" in cli(*command, "--json", status=1).stderr
    cli("predict", tmp_path/"missing", 1, status=1)


def test_existing_commands_still_run_without_numpy():
    path = ROOT / "examples/pendulum.csv"
    for command in ("inspect", "compare"):
        result = cli(command, path, "--x", "length_m", "--y", "period_s", "--json", bare=True)
        assert json.loads(result.stdout)
    assert "NumPy" in cli("predict", "model", 3, status=1, bare=True).stderr
    for command in ("inspect", "compare", "train", "select", "predict", "evaluate"):
        assert "--help" in cli(command, "--help", bare=True).stdout


def test_frozen_stage7_example_distinguishes_validation_and_economy(tmp_path):
    # Stage 7's 100-row standard-noise linear trial, independent data draw 2.
    # Only the development partitions are reconstructed.
    trial = stage7.Trial("linear", 100, 1, 2)
    for part in ("train", "validation"):
        data = stage7.observations(trial, part)
        np.savetxt(tmp_path/part, np.hstack((data.x, data.y)), header="x,y", comments="", delimiter=",")
    for strategy, expected in (("validation", "quadratic"), ("economy", "linear")):
        result = cli("select", tmp_path/"train", "--validation", tmp_path/"validation",
                     "--x", "x", "--y", "y", "--strategy", strategy,
                     "--output", tmp_path/(strategy+".json"), "--json")
        report = json.loads(result.stdout)
        assert report["model"] == expected
        assert report["candidates"]["quadratic"]["validation"]["rmse"] == pytest.approx(0.1851581667)
        assert report["candidates"]["linear"]["validation"]["rmse"] == pytest.approx(0.1862152690)


def test_failed_candidate_is_explicit_in_comparison(tmp_path):
    model = tmp_path/"selected"
    result = cli("select", *DEVELOP, "--learning-rate", "1e300", "--output", model, "--json")
    report = json.loads(result.stdout)
    assert "NN-001" in report["skipped"] and "NN-001" not in report["candidates"]
    assert report["model"] in report["candidates"]
    assert "NN001" in checkpoint.load(model)["skipped"]


def test_validation_cannot_change_scalers_or_training_fingerprint(tmp_path, trained):
    changed = tmp_path/"changed"
    xs, _ = load_pairs(VALIDATION, "radians", "signal")
    changed.write_text("radians,signal\n"+"".join(f"{x},100\n" for x in xs))
    path = tmp_path/"new"
    cli("train", TRAIN, "--validation", changed, "--x", "radians", "--y", "signal",
        "--output", path)
    old, new = checkpoint.load(trained), checkpoint.load(path)
    assert old["training"] == new["training"]
    assert old["validation"]["sha256"] != new["validation"]["sha256"]
    for key in ("x", "y"):
        assert old["state"][key] == new["state"][key]
