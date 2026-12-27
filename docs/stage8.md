# FRIDAY · CLI training, comparison and persistence

The model commands use the existing NumPy extra and run locally. The
original inspection and three-regression comparison remain available.
Use the [installation instructions](../README.md#nn-001-research--stages-18)
if the neural extra is missing. No hosted model or API key is needed.

## Reproduce the example

Run from the repository root. Choose one development command before
scoring your final test set. The examples use separate new output names.
Reruns require fresh filenames.

```sh
.venv/bin/ai-rd train examples/sine-train.csv \
  --validation examples/sine-validation.csv --x radians --y signal \
  --output artifacts/stage8/nn.json

.venv/bin/ai-rd select examples/sine-train.csv \
  --validation examples/sine-validation.csv --x radians --y signal \
  --strategy economy --output artifacts/stage8/chosen.json

.venv/bin/ai-rd predict artifacts/stage8/chosen.json 0 1.57 7
.venv/bin/ai-rd evaluate artifacts/stage8/chosen.json examples/sine-test.csv --json
```

The supplied example uses sin(x). Training contains 70 equally spaced
inputs on [0, 2π]. A Python `random.Random(8)` stream supplied 15 uniform
validation points followed by 15 independent in-range test inputs. Five
extra test points extend the right edge by 5% to 25% of the training span.

## Command behavior

| Command | Inputs and result |
|---|---|
| `inspect` | Descriptive analysis of one CSV. |
| `compare` | Original seeded regression comparison on one CSV, including evaluation of its winner. |
| `train` | Fit NN-001 using training rows and restore the best validation checkpoint. Save the inference file. |
| `select` | Show training and validation scores for all eligible candidates. Save the winner under the specified rule. |
| `predict` | Load a model and predict at one or more finite X values in original units. Flag extrapolation. |
| `evaluate` | Use saved column names and score one frozen model. Report MAE, RMSE and R² overall and by range when present. |

Every command supports `--help`, `--json` and `--verbose`. Diagnostics go to
standard error. Exit codes are 0 for success, 1 for data, model or runtime
errors and 2 for usage errors. R² is `null` in JSON when undefined.

Use UTF-8 CSVs with a header and up to 10,000 rows each. Supply distinct
column names and at least two different training X values. Repeated inputs
belong in one partition only. The model workflow rejects overlapping X
groups even when labels change. Only training rows determine the scalers
and gradient updates. Hold test data aside until the configuration and
choice are final. Repeatedly changing a model after seeing test scores
invalidates that assessment. Exact X checks cannot identify all forms
of dependence, including multiple measurements on one subject.

## Selection and reproducibility

The [Stage 7 rules](stage7-protocol.md#decision-rules) use training target
scale for numerical ties. All eligible models are fitted for comparison.

- `validation` (default) minimizes validation RMSE.
- `economy` prefers a closed-form model within 2% of the minimum. Within
  that band it favors fewer parameters among candidates within 1% of the
  best closed-form validation RMSE.
- `simple` chooses by validation RMSE among the four baselines only.

Negative development inputs exclude square-root regression. The comparison
lists failed or ineligible candidates and the reason. Direct NN-001 training
fails if optimization fails. A future negative X for a saved square-root
model produces an error. Evaluation never switches models.

The default 1 → 16 → 16 → 1 network uses Float64, tanh hidden layers and
a linear output. The optimizer is mini-batch gradient descent. Defaults
are `--epochs 180 --learning-rate 0.02 --patience 25 --min-delta 1e-5`
and `--initial-seed 42 --shuffle-seed 42`. Batch size defaults to training
rows divided by 14, rounded down with a minimum of 1. This matches Stage 7
at its three training sizes. Override with `--batch-size`. The minimum
improvement threshold is in normalized validation MSE units. Preserve
row order, settings and runtime for reproducing a run.

## Persistence and verification

The [inference file decision](decisions/0003-friday-inference-files.md)
describes atomic publication, validation and privacy limitations. The
`friday-model-v1` JSON document includes the selected state, architecture,
normalization, configuration, development metrics, seeds and provenance.
For a successful neural fit it includes completed epochs, best epoch and
stopping reason. Keep it private. The loader rejects files over 4 MiB,
unsupported versions, malformed schemas, damaged checksums, incompatible
weights and invalid scalers. Python's Stage 5 `.npz` snapshots retain their
existing `load_checkpoint` API and full loss history. CLI files are for
inference and do not support resuming optimization.

In the example, economy selected NN-001. The measured in-range test RMSE
was 0.122709 and the extrapolation RMSE was 0.577200. These scores describe
one illustrative dataset. The general comparison remains in [Stage 7](stage7.md).

The complete suite passed 330 tests with `.venv/bin/python -m pytest -q -W error`
on Python 3.14.10 and NumPy 2.5.5. The 77 new cases cover both CLI and
file behavior. Predictions for identical single and batched inputs matched
the in-memory Float64 bytes after reload on this machine. Different
platforms, BLAS builds or batch shapes can change floating-point rounding.
All six commands ran successfully. The original two also ran with
third-party packages disabled. An additional replay of 24 selections
across eight Stage 7 development datasets reproduced the saved states and
development scores exactly, without loading the independent test sets.
