"""Command-line entry point for AI_RD."""

import argparse
import json
import logging
from dataclasses import asdict
from pathlib import Path

from .analysis import Inspection, inspect_csv


def _number(value: float | None) -> str:
    return "undefined" if value is None else f"{value:.8g}"


def _display(report: Inspection) -> None:
    print(f"Observations: {report.rows}")
    for axis, column in (("X", report.x), ("Y", report.y)):
        print(f"{axis} {column.name!r}")
        print(f"  min {_number(column.minimum)}   max {_number(column.maximum)}")
        print(f"  mean {_number(column.mean)}   sample SD {_number(column.sample_stddev)}")
    print(f"Pearson r: {_number(report.pearson_r)}")
    if report.pearson_r is None:
        print("Correlation requires at least two observations and variation in both columns.")


def main() -> int:
    parser = argparse.ArgumentParser(prog="ai-rd", description="Local numerical research")
    commands = parser.add_subparsers(required=True)
    inspect = commands.add_parser("inspect", help="check and summarize paired CSV measurements")
    inspect.add_argument("csv", type=Path, help="UTF-8 CSV with a header")
    inspect.add_argument("--x", required=True, help="input column name")
    inspect.add_argument("--y", required=True, help="target column name")
    inspect.add_argument("--json", action="store_true", help="print a JSON report")
    inspect.add_argument("--verbose", action="store_true", help="log progress to stderr")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s: %(message)s",
    )
    logging.info("Reading paired measurements")
    try:
        report = inspect_csv(args.csv, args.x, args.y)
    except (OSError, ValueError) as exc:
        logging.error("%s", exc)
        return 1

    logging.info("Validated %d observations", report.rows)
    if args.json:
        print(json.dumps(asdict(report), indent=2, allow_nan=False))
    else:
        _display(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
