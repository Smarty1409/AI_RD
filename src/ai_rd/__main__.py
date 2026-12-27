"""Command-line entry point for AI_RD."""

import argparse
import json
import logging
from dataclasses import asdict
from pathlib import Path

from .analysis import Inspection, inspect_csv, parse_number
from .comparison import Comparison, Scores, compare_csv


def _number(value: float | None) -> str:
    return "undefined" if value is None else f"{value:.8g}"


def _prediction_input(text: str) -> float:
    try:
        return parse_number(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _display(report: Inspection) -> None:
    print(f"Observations: {report.rows}")
    for axis, column in (("X", report.x), ("Y", report.y)):
        print(f"{axis} {column.name!r}")
        print(f"  min {_number(column.minimum)}   max {_number(column.maximum)}")
        print(f"  mean {_number(column.mean)}   sample SD {_number(column.sample_stddev)}")
    print(f"Pearson r: {_number(report.pearson_r)}")
    if report.pearson_r is None:
        print("Correlation requires at least two observations and variation in both columns.")


def _metrics(scores: Scores) -> str:
    return f"MAE {scores.mae:.6g}   RMSE {scores.rmse:.6g}   R² {_number(scores.r2)}"


def _display_comparison(report: Comparison) -> None:
    print(f"X {report.x!r}   Y {report.y!r}   seed {report.seed}")
    print(
        f"Rows: {report.training_rows} training, {report.validation_rows} validation, "
        f"{len(report.held_out)} test"
    )
    print("Validation (lower RMSE is better)")
    for name, scores in report.validation.items():
        print(f"  {name:12} {_metrics(scores)}")
    for name, reason in report.skipped.items():
        print(f"  {name:12} skipped: {reason}")

    model = report.model
    feature = "sqrt(X)" if model.family == "square-root" else "X"
    formula = f"{model.intercept:.8g} {model.slope:+.8g} z"
    if model.family == "quadratic":
        formula += f" {model.curvature:+.8g} z²"
    print(f"Selected: {model.family}")
    print(f"  Y = {formula}")
    print(f"  z = ({feature} - ({model.center})) / {model.scale}")
    print(f"Held-out test: {_metrics(report.test)}")
    for p in report.held_out[:5]:
        flag = " (extrapolation)" if p.extrapolation else ""
        print(f"  X={p.x}   observed={_number(p.actual)}   predicted={p.predicted:.8g}{flag}")
    if len(report.held_out) > 5:
        print("  Showing the first 5 test rows. Use --json for all predictions.")
    if report.prediction is not None:
        p = report.prediction
        kind = "extrapolation" if p.extrapolation else "within training range"
        print(f"Prediction at X={p.x}: Y={p.predicted:.8g} ({kind})")


def main() -> int:
    parser = argparse.ArgumentParser(prog="ai-rd", description="FRIDAY — local numerical research")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="check and summarize paired CSV measurements")
    compare = commands.add_parser("compare", help="fit, compare and test mathematical models")
    for command in (inspect, compare):
        command.add_argument("csv", type=Path, help="UTF-8 CSV with a header")
        command.add_argument("--x", required=True, help="input column name")
        command.add_argument("--y", required=True, help="target column name")
        command.add_argument("--json", action="store_true", help="print a JSON report")
        command.add_argument("--verbose", action="store_true", help="log progress to stderr")
    compare.add_argument("--seed", type=int, default=42, help="input split seed (default: 42)")
    compare.add_argument("--predict", type=_prediction_input, metavar="X", help="predict Y at a new X")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )
    logging.info("Reading paired measurements")
    try:
        if args.command == "compare":
            report = compare_csv(args.csv, args.x, args.y, seed=args.seed, predict=args.predict)
        else:
            report = inspect_csv(args.csv, args.x, args.y)
    except (OSError, ValueError, OverflowError) as exc:
        logging.error("%s", exc)
        return 1

    if isinstance(report, Comparison):
        logging.info("Selected %s by validation RMSE", report.model.family)
    else:
        logging.info("Validated %d observations", report.rows)
    if args.json:
        print(json.dumps(asdict(report), indent=2, allow_nan=False))
    elif isinstance(report, Comparison):
        _display_comparison(report)
    else:
        _display(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
