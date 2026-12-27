"""Read paired measurements and compute descriptive statistics offline."""

import csv
import math
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

MAX_ROWS = 10_000


@dataclass(frozen=True)
class ColumnSummary:
    name: str
    minimum: float
    maximum: float
    mean: float
    sample_stddev: float | None


@dataclass(frozen=True)
class Inspection:
    rows: int
    x: ColumnSummary
    y: ColumnSummary
    pearson_r: float | None


def parse_number(text: str) -> float:
    """Parse a CSV cell or prediction argument without silently rounding to zero."""
    try:
        value = float(text)
    except ValueError:
        raise ValueError("expected a number") from None
    if value == 0:
        mantissa = text.lower().partition("e")[0]
        if any(c.isdecimal() and int(c) != 0 for c in mantissa):
            raise ValueError("numeric underflow, rescale values")
    return value


def _number(cell: str, column: str, line: int) -> float:
    if not cell.strip():
        raise ValueError(f"line {line}, column {column!r}: missing value")
    try:
        value = parse_number(cell)
    except ValueError as exc:
        raise ValueError(f"line {line}, column {column!r}: {exc}") from exc
    if not math.isfinite(value):
        raise ValueError(f"line {line}, column {column!r}: expected a finite number")
    return value


def load_pairs(path: Path, x: str, y: str) -> tuple[list[float], list[float]]:
    """Read two named columns without dropping or reordering observations."""
    if x == y:
        raise ValueError("choose distinct columns for --x and --y")
    xs: list[float] = []
    ys: list[float] = []
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        try:
            header = [name.strip() for name in next(reader, [])]
            if not header or not all(header):
                raise ValueError("expected a CSV header with non-empty column names")
            if len(set(header)) != len(header):
                raise ValueError("duplicate column names in CSV header")
            for name in (x, y):
                if name not in header:
                    raise ValueError(f"column {name!r} is missing from the CSV header")
            ix, iy = header.index(x), header.index(y)
            for row in reader:
                if not row:
                    continue
                if len(row) != len(header):
                    raise ValueError(
                        f"line {reader.line_num}: expected {len(header)} fields, "
                        f"found {len(row)}"
                    )
                if len(xs) >= MAX_ROWS:
                    raise ValueError(f"input exceeds the {MAX_ROWS:,}-row limit")
                xs.append(_number(row[ix], x, reader.line_num))
                ys.append(_number(row[iy], y, reader.line_num))
        except csv.Error as exc:
            raise ValueError(f"invalid CSV near line {reader.line_num}: {exc}") from exc
        except UnicodeDecodeError as exc:
            raise ValueError("expected a UTF-8 encoded CSV file") from exc
    if not xs:
        raise ValueError("no observations below the CSV header")
    return xs, ys


def split_indices(xs: list[float], seed: int) -> tuple[list[int], list[int], list[int]]:
    # Keep replicate measurements together. Sorting makes group membership
    # independent of input file order. Never use targets to create the split.
    groups = sorted(set(xs))
    if len(groups) < 5:
        raise ValueError("comparison requires at least 5 distinct input values")
    random.Random(seed).shuffle(groups)
    size = max(1, round(len(groups) * 0.15))
    test_inputs = set(groups[:size])
    validation_inputs = set(groups[size : 2 * size])
    train, validation, test = [], [], []
    for index, x in enumerate(xs):
        if x in test_inputs:
            test.append(index)
        elif x in validation_inputs:
            validation.append(index)
        else:
            train.append(index)
    return train, validation, test


def _summarize(name: str, values: list[float]) -> ColumnSummary:
    try:
        deviation = statistics.stdev(values) if len(values) > 1 else None
    except OverflowError as exc:
        raise ValueError(f"rescale column {name!r}: standard deviation too large") from exc
    return ColumnSummary(name, min(values), max(values), statistics.mean(values), deviation)


def _scaled(values: list[float]) -> list[float]:
    # Pearson r is scale invariant. Power-of-two scaling keeps the sums of
    # squares in range without rounding away differences between close values.
    exponent = math.frexp(max(map(abs, values)))[1]
    first = math.ldexp(values[0], -exponent)
    return [math.ldexp(v, -exponent) - first for v in values]


def inspect_csv(path: Path, x: str, y: str) -> Inspection:
    """Report sample statistics. Undefined statistics are represented by None."""
    xs, ys = load_pairs(path, x, y)
    x_stats = _summarize(x, xs)
    y_stats = _summarize(y, ys)
    r = None
    if x_stats.minimum != x_stats.maximum and y_stats.minimum != y_stats.maximum:
        r = statistics.correlation(_scaled(xs), _scaled(ys))
        if not math.isfinite(r):
            raise ValueError("rescale the selected columns to compute correlation")
        # Rounding on perfectly linear pairs can yield ±1.0000000000000002.
        r = max(-1.0, min(1.0, r))
    return Inspection(len(xs), x_stats, y_stats, r)
