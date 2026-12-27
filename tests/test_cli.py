import json
import subprocess
import sys
from pathlib import Path

import pytest


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "ai_rd", "inspect", *args],
        capture_output=True,
        text=True,
        timeout=10,
    )


def test_included_example():
    csv = Path(__file__).resolve().parents[1] / "examples" / "pendulum.csv"
    result = run_cli(csv, "--x", "length_m", "--y", "period_s")
    assert result.returncode == 0, result.stderr
    assert not result.stderr
    assert "Observations: 10" in result.stdout
    assert "mean 1.425" in result.stdout
    assert "Pearson r: 0.98894952" in result.stdout


def test_machine_readable_output_separate_from_logs(tmp_path):
    csv = tmp_path / "space in name.csv"
    csv.write_text("x,y\n1,8\n2,8\n", encoding="utf-8")
    result = run_cli(csv, "--x", "x", "--y", "y", "--json", "--verbose")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["pearson_r"] is None
    assert report["x"]["sample_stddev"] == pytest.approx(0.70710678118)
    assert report["y"]["mean"] == 8
    assert "Validated 2 observations" in result.stderr


def test_bad_input_does_not_echo_cells_or_print_partial_json(tmp_path):
    csv = tmp_path / "data.csv"
    csv.write_text("a,b\n1,2\n3,private-cell", encoding="utf-8")
    result = run_cli(csv, "--x", "a", "--y", "b", "--json", "--verbose")
    assert result.returncode == 1
    assert not result.stdout
    assert "line 3, column 'b'" in result.stderr
    assert "private-cell" not in result.stderr
    assert "Traceback" not in result.stderr


def test_missing_file_and_missing_option_have_different_exit_codes(tmp_path):
    path = tmp_path / "missing.csv"
    missing = run_cli(path, "--x", "x", "--y", "y")
    assert missing.returncode == 1
    assert "missing.csv" in missing.stderr
    assert "Traceback" not in missing.stderr
    usage = run_cli(path, "--x", "x")
    assert usage.returncode == 2
    assert "--y" in usage.stderr
