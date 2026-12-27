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


def _model_commands(commands) -> None:
    train = commands.add_parser("train", help="train and save NN-001 using separate validation data")
    select = commands.add_parser("select", help="compare candidates on validation data and save one")
    select.add_argument("--strategy", choices=("validation", "economy", "simple"),
                        default="validation", help="minimum validation RMSE (default), cost-aware "
                        "selection (economy), or baselines only (simple)")
    train.set_defaults(strategy="neural")
    for command in (train, select):
        command.add_argument("training", type=Path, help="training CSV")
        command.add_argument("--validation", type=Path, required=True, help="disjoint validation CSV")
        command.add_argument("--x", required=True, help="input column name")
        command.add_argument("--y", required=True, help="target column name")
        command.add_argument("--output", type=Path, required=True, help="new FRIDAY model file")
        command.add_argument("--epochs", type=int, default=180, help="epoch cap (default: 180)")
        command.add_argument("--batch-size", type=int, help="default: training rows // 14, minimum 1")
        command.add_argument("--learning-rate", type=_prediction_input, default=0.02,
                             help="gradient descent step size (default: 0.02)")
        command.add_argument("--patience", type=int, default=25,
                             help="epochs without meaningful improvement (default: 25)")
        command.add_argument("--min-delta", type=_prediction_input, default=1e-5,
                             help="normalized validation MSE improvement threshold (default: 1e-5)")
        command.add_argument("--initial-seed", type=int, default=42, help="Xavier seed (default: 42)")
        command.add_argument("--shuffle-seed", type=int, default=42, help="first shuffle seed (default: 42)")
    predict = commands.add_parser("predict", help="predict from a saved FRIDAY model")
    evaluate = commands.add_parser("evaluate", help="score a saved model on independent test data")
    for command in (predict, evaluate):
        command.add_argument("model", type=Path, help="saved FRIDAY model file")
    predict.add_argument("values", type=_prediction_input, nargs="+", metavar="X")
    evaluate.add_argument("test", type=Path, help="test CSV using the saved column names")
    for command in (train, select, predict, evaluate):
        command.add_argument("--json", action="store_true", help="print a JSON report")
        command.add_argument("--verbose", action="store_true", help="log progress to stderr")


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


def _display_model(report: dict) -> None:
    print(f"FRIDAY  |  {report['model']}")
    if "candidates" in report:
        print(f"{report['training_rows']} training rows, {report['validation_rows']} validation rows")
        for name, scores in report["candidates"].items():
            count = scores["parameters"]
            print(f"{name} ({count} parameter{'s' if count != 1 else ''})")
            for part in ("training", "validation"):
                print(f"  {part:10} {_metrics(Scores(**scores[part]))}")
            if "epochs" in scores:
                print(f"  {scores['epochs']} epochs, best {scores['best_epoch']}, {scores['stop_reason']}")
        for name, reason in report["skipped"].items():
            print(f"{name} skipped — {reason}")
        print(f"Saved {report['model']} ({report['strategy']}) to {report['output']}")
    elif "test" in report:
        test = report["test"]
        for label in ("test", "interpolation", "extrapolation"):
            section = test if label == "test" else test.get(label)
            if section:
                scores = Scores(section["mae"], section["rmse"], section["r2"])
                print(f"{label} ({section['rows']} rows)  {_metrics(scores)}")
    else:
        for row in report["predictions"]:
            kind = "extrapolation" if row["extrapolation"] else "within training range"
            print(f"{report['x']}={row['x']}  {report['y']}={row['predicted']}  ({kind})")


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
    _model_commands(commands)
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
    try:
        if args.command not in ("inspect", "compare"):
            try:
                from .model_cli import run
            except ModuleNotFoundError as exc:
                if exc.name != "numpy":
                    raise
                raise ValueError("FRIDAY model commands require NumPy. Install the neural extra.") from exc
            result = run(args)
            if args.json:
                print(json.dumps(result, indent=2, allow_nan=False))
            else:
                _display_model(result)
            return 0
        logging.info("Reading paired measurements")
        if args.command == "compare":
            report = compare_csv(args.csv, args.x, args.y, seed=args.seed, predict=args.predict)
        else:
            report = inspect_csv(args.csv, args.x, args.y)
    except (OSError, ValueError, ArithmeticError) as exc:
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
