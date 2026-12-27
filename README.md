# AI_RD — Aryan's AI Research & Development

Phase 1 (v0.1.0) inspects paired numerical measurements in a local CSV.
It validates the data and reports descriptive statistics before any model fitting.
No model, network connection or external service is needed to run it.

## Try it

From the repository root, use Python 3.12 or newer. Initial installation may
download build tools and pytest. The runtime uses only the standard library.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/ai-rd inspect examples/pendulum.csv --x length_m --y period_s
```

The example contains 10 synthetic, rounded measurements. Expect a mean period
of 1.425 seconds and Pearson's r of about 0.98895. A high correlation alone
does not establish a linear law or causality.

For your own data, replace the path and column names. Add `--json` for a
machine-readable report or `--verbose` for progress on standard error.
The command reads the file without modifying it or storing a copy.

## Input and results

- Use a comma-delimited UTF-8 file with a header. A UTF-8 BOM is accepted.
  Column names are case-sensitive, nonempty and unique after trimming.
- Choose two distinct columns. Each must contain finite numbers. Additional
  columns can contain text. Every record must match the header width.
- Empty lines between records are ignored. Missing or invalid measurements
  stop the inspection. No observations are imputed or silently dropped.
- The inspector accepts 1–10,000 observations. It reports count, minimum,
  maximum, arithmetic mean, sample standard deviation (denominator n − 1)
  and Pearson correlation. One row gives undefined sample deviations.
  Correlation is undefined for one row or a constant column.
  Undefined values appear as `null` in JSON.
- Exit codes are `0` for success, `1` for input or calculation failure and
  `2` for invalid command arguments. Diagnostics go to standard error.

Keep private inputs in the Git-ignored `datasets/` directory. Use nonsensitive
filenames and column names because they can appear in reports or diagnostics.

## Development

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pip check
```

The [first architecture decision](docs/decisions/0001-local-csv-inspection.md)
describes the boundary between computation and the CLI. The next planned
milestone is mathematical model fitting and prediction.
