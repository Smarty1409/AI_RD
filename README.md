# FRIDAY — AI_RD

FRIDAY is the user-facing name of Aryan's local AI research system. AI_RD
is the repository and NN-001 is its neural-network research project.

## Native Mac conversation, push-to-talk and controlled launches · Stage 14A.6

Choose **Allow mic…** for the macOS prompt, then **Talk · 7s** for a single
local English command. Wait for **Listening**, say “Open Calculator” and
press **Finish** or wait for the timer. **Cancel** discards the take.
Review the app and click **Approve once** yourself. Voice cannot approve.
See [native voice controls](docs/stage14a.md#stage-14a6--native-push-to-talk).

Open **build/FRIDAY.app** in Finder. Once **Python worker · Ready**
appears, type **Summarize a sample** and press Return. Answer **sine** to
preview the proposed task. Try **Check AI_RD**, then **Open it**, or ask
**What is my preferred sample?** if you've granted FRIDAY memory access.
The offline planner still produces previews. Try **FRIDAY, open WhatsApp**,
**Launch Spotify**, **Open my browser** or **Open VS Code** to look up an
installed app. Check the resolved name, path, bundle ID and signer, then
click **Approve once** or **Decline**. Each click applies to one request.
See [discovery and verification limits](docs/decisions/0014-installed-apps.md).
**Open AI_RD in VS Code** and **Open https://example.com** remain separate actions.
The workspace additionally requires the existing Stage 9 grant. No chat
message can approve a launch, edit memory or change grants. The CLI is unchanged.

**Cancel** interrupts a pending chat request and starts a fresh session.
During launch it requests cancellation. Already dispatched effects cannot be undone.
**New chat** clears the visible conversation. Closing the window keeps the
session alive. Choose **FRIDAY → Quit FRIDAY** to stop the app and worker.
Emergency Stop disables the session until you quit and reopen FRIDAY.

Build locally with `./scripts/build_macos.sh` after reviewing the checkout.
The development bundle pins the local interpreter, installation and Python
source. Rebuild after changing those inputs. See the
[build and review guide](docs/stage14a.md).

## YouTube playback · Stage 13

Preview the request locally before granting any browser access.

```sh
.venv/bin/friday browsers
.venv/bin/friday plan "Find Techno Gamerz's latest YouTube video and play it."
```

The [browser guide](docs/stage13.md) covers one-channel authorization,
keyboard approval, playback verification and cancellation. The initial
adapter uses a separate Google Chrome window on macOS.

## Local English voice · Stage 12

On a supported Mac, try a recorded command without opening the microphone.

```sh
.venv/bin/friday voice --file command.wav --wake --planner offline
```

Use a 16 kHz mono PCM16 WAV up to 12 seconds long, starting with “Hey
Friday”. Review the plan and type `run` in a terminal to approve it. For
key-activated listening, permission controls and measured limitations,
see the [voice guide](docs/stage12.md). Live trials found frequent errors on the AI_RD name.

## Personal memory · Stage 11

Memory starts disabled. Use `friday grant --memory read` for recall and
inspection. Write access also enables editing and a rolling summary of
verified chat tasks. See the [memory guide](docs/stage11.md) for the
supported fields, corrections, expiry, deletion and privacy limits.
Remembered actions still require a fresh preview and live tool grants.

## FRIDAY text conversations · Stage 10

Preview an ordered plan or start a local text conversation on the Mac.
These examples work with the editable install in this source checkout.

```sh
.venv/bin/friday plan "Check AI_RD, then open it" --json
.venv/bin/friday chat
```

Plans require review and separate tool grants before execution. The
[conversation guide](docs/stage10.md) covers clarification, permission
scope, offline fallback, model evaluation and safe retries.

## FRIDAY local action · Stage 9

On the registered Mac, the separate `friday` command can open this AI_RD
checkout in a dedicated VS Code window and verify the folder. Permission
starts disabled. See the [local action guide](docs/stage9.md) for granting,
previewing, running, canceling and revoking this single offline action.
The [executor decision](docs/decisions/0004-local-workspace-executor.md)
describes the local trust boundary and the limits of verification.

## Numerical research CLI

Version 0.2.0 inspects paired numerical measurements, compares three mathematical
relationships and tests predictions on unseen inputs from a local CSV.
No model, network connection or external service is needed to run it.

## Try it

From the repository root, use Python 3.12 or newer. Initial installation may
download build tools and pytest. The runtime uses only the standard library.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test]'
.venv/bin/ai-rd inspect examples/pendulum.csv --x length_m --y period_s
.venv/bin/ai-rd compare examples/pendulum.csv --x length_m --y period_s --predict 0.64
```

The example contains 10 synthetic, rounded measurements. Expect a mean period
of 1.425 seconds and Pearson's r of about 0.98895. A high correlation alone
does not establish a linear law or causality.

With the default seed of 42, the square-root model wins on validation RMSE.
It predicts **1.606 seconds at 0.64 m**. The two held-out lengths are 0.4 and
0.8 m, with a mean absolute error of about 0.00362 seconds. Two observations
demonstrate the workflow but give little evidence about future accuracy.

For your own data, replace the path and column names. Add `--json` for a
machine-readable report or `--verbose` for progress on standard error.
The command reads the file without modifying it or storing a copy.

## Compare relationships

`compare` requires at least five distinct X values. It fits least-squares
models with an intercept, using X, √X or X and X². If any input is negative,
the square-root model is skipped. The report lists skipped models and reasons.

1. The command shuffles distinct X values with `--seed` (default 42).
   About 70% go to training, 15% to validation and 15% to testing.
   Repeated X values stay together, so row counts may differ from these ratios.
2. The model with the lowest validation root mean squared error (RMSE) wins.
   Numerical ties favor linear, then square-root, then quadratic.
3. Only the winner is evaluated on the test rows. MAE and RMSE are in Y units.
   R² can be negative. It is reported as undefined for constant targets,
   a single row or a ratio outside the floating-point range. The last case
   still permits selection by finite RMSE.
   Text shows up to five test predictions. JSON includes **all held-out X and
   Y measurements** alongside predictions, so treat it as data when sharing.
4. Optional `--predict X` evaluates that same model at a supplied value. Values
   outside the training range are flagged as extrapolation. A square-root
   winner cannot predict at a negative X.

The equation uses `z = (feature(X) - center) / scale`, where the feature is
√X for square-root regression and X otherwise. The displayed equation is
rounded. To reproduce predictions, use `Model(**report["model"]).predict(x)`
from `ai_rd.regression` with the parsed JSON report. The model includes
`intercept_correction` to retain the low-order part of a rounded intercept.

Use this split for independent measurements. Time series and data grouped by
subject need a different split. Choose a seed before running the comparison.
Picking a seed based on test scores compromises the held-out evaluation.
The winner can still fit poorly. See the [verification results](docs/verification-v0.2.0.md)
for examples involving noise and extrapolation.

## Input and results

- Use a comma-delimited UTF-8 file with a header. A UTF-8 BOM is accepted.
  Column names are case-sensitive, nonempty and unique after trimming.
- Choose two distinct columns. Each must contain finite numbers. Additional
  columns can contain text. Every record must match the header width.
- Values use binary64 precision. Nonzero inputs that round to zero are
  rejected. Rescale before loading if nearby X values round to the same float.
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

Architecture decisions cover [CSV inspection](docs/decisions/0001-local-csv-inspection.md)
and [regression evaluation](docs/decisions/0002-regression-evaluation.md).

## FRIDAY model commands

With the optional neural extra installed, use `train` for NN-001 or `select`
to compare candidates and save one model. Use `predict` for new inputs and
`evaluate` for a separate test CSV. The [Stage 8 guide](docs/stage8.md)
includes a runnable example, the three decision rules and checkpoint limits.
The original `inspect` and `compare` commands still use only the standard library.

## NN-001 research — Stages 1–8

The optional NumPy path prepares Float64 data, computes predictions and
gradients, and supports fixed-rate gradient descent on training rows.
Install both extras to run its tests alongside the original CLI and regression
suite. With only the test extra, the NumPy-specific tests skip if NumPy is absent.

```sh
.venv/bin/python -m pip install -e '.[neural,test]'
.venv/bin/python -m pytest -q -W error
```

Run this Python example from the repository root.

```python
from pathlib import Path
from ai_rd.analysis import load_pairs
from ai_rd.gradient_check import check_gradients
from ai_rd.neural import NN001
from ai_rd.optimization import mini_batch_pass
from ai_rd.training import prepare_training

x, y = load_pairs(Path("examples/pendulum.csv"), "length_m", "period_s")
data = prepare_training(x, y, seed=42)
print(data.train.x.shape, data.validation.x.shape)  # (6, 1) (2, 1)
network = NN001.initialize(seed=42)
result = network.forward(data.train.x)
print(result.hidden1.shape, result.hidden2.shape)  # (6, 16) (6, 16)
print(result.output.shape)                        # (6, 1)
loss, gradients = network.loss_and_gradients(data.train.x, data.train.y)
print(loss, gradients["w2"].shape)                # normalized MSE, (16, 16)
checks = check_gradients(network, data.train.x, data.train.y)
print({name: check.discrepancy for name, check in checks.items()})
update = mini_batch_pass(network, data.train.x, data.train.y,
                         learning_rate=0.01, batch_size=4, seed=7)
print(update.steps, update.loss_before, update.loss_after)
updated_network = update.network
```

Only training rows determine the population mean and standard deviation for
each column. A constant target uses unit scale. Both partitions use those
frozen statistics. Arrays are independent read-only copies. The returned
object contains no test rows. Keep the source row order and seed fixed when
recovering the held-out indices with `ai_rd.analysis.split_indices`.

Inputs and targets must be nonempty real columns of the same shape `(n, 1)`.
For loss alone, use `ai_rd.neural.mean_squared_error(predictions, targets)`.
The numerical checker takes 642 additional forward passes, so use a small
reference batch.

`mini_batch_pass` shuffles the supplied rows once, including any short final
batch. For one simultaneous update, use `gradient_step(network, x, y,
learning_rate=0.01)` from `ai_rd.optimization`. Both functions return a new
network. They leave the source untouched, even on failure. A material rise
in the current batch's MSE rejects the step. Whole-pass loss can still rise.
Use training rows only. The [research protocol](docs/nn-001.md) records the
optimization checks and the limits of training-loss measurements.

### Train with validation-based early stopping

The trainer accepts only the development data from `prepare_training`. Use a
new checkpoint path for each run, or omit it for an in-memory run.

```python
import numpy as np
from ai_rd.lifecycle import TrainingConfig, load_checkpoint, train
from ai_rd.training import prepare_training

x = np.linspace(-1, 1, 1000)
data = prepare_training(x, x**2, seed=42)
config = TrainingConfig(epochs=400, batch_size=32, learning_rate=0.01,
                        patience=20, min_delta=1e-4, initial_seed=42, shuffle_seed=42)
path = "artifacts/example-run/best.npz"
run = train(data, config=config, checkpoint_path=path)
print(run.stop_reason, run.best, run.history[-1])
saved = load_checkpoint(path)
print(saved.network.forward(data.validation.x).output.shape)  # (150, 1)
```

`run.history` includes epoch zero and both normalized losses for every completed
epoch. `run.network` holds the lowest-validation-loss weights even when the
epoch budget is exhausted. To start from existing weights, supply
`initial_network=network`. Training works on a copy. The checkpoint includes
the fitted scalers, configuration, history and reproducibility metadata.
Validation guides model selection, so these losses cannot establish accuracy
on unseen test data.

### Stage 6 research results

The [nonlinear learning report](docs/stage6.md) and [seed summary](docs/stage6-summary.csv)
cover 512 local fits. NN-001 approximated sine, cubic and exponential
relationships on independent in-range observations. Matching formulas
performed better on linear, quadratic and square-root tasks. Extrapolation
was unreliable. The report includes controls, failure cases and replay instructions.

### Stage 7 comparative evaluation

The [comparison report](docs/stage7.md) evaluates model choice using independent
data replications. The [protocol](docs/stage7-protocol.md) describes the frozen
selection rules, bootstrap intervals and independent verification steps.
This study leaves the existing `ai-rd compare` command unchanged.
