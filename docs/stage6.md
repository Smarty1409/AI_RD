# Stage 6 · Nonlinear learning and overfitting

## Protocol

NN-001 has 321 parameters. The primary panel crosses 14 conditions with
100, 1,000 and 10,000 observations and initialization seeds 7, 19, 42, 73
and 101. Each size has 70% training, 15% validation and 15% independent
interpolation observations. A further 15% of that size is generated separately
for right-side extrapolation. No test measurement is needed to generate the
development partitions.

| Function | Training domain | Noisy version, Gaussian σ |
|---|---|---:|
| 1 + 2x | [0, 4] | 0.20 |
| x² | [−1, 1] | 0.03 |
| √x | [0, 4] | 0.05 |
| sin(x) | [0, 2π] | 0.07 |
| x³ | [−2, 2] | 0.30 |
| exp(x) | [0, 4] | 1.40 |

Inputs are uniform with both endpoints included in training. The two controls
on [0, 2π] are standard Gaussian noise independent of x and sine targets
permuted independently within each partition. No label crosses partitions.
Clean and noisy variants share X. Noise draws are paired across laws within
the same size and data seed. Seed 7319 defines the primary data. Independent
NumPy streams indexed by row count and partition generate inputs, noise and
permutations. The extrapolation interval extends a quarter of the training
span beyond the upper endpoint. It is a directional stress test only.

All fits use identical observations within a condition. NN-001, a 13-parameter
network with one four-unit hidden layer and a 97-parameter network with
two eight-unit hidden layers use Xavier initialization, tanh, linear output
and the same verified Stage 4–5 optimizer and validation selection. The
capacity comparison covers noisy quadratic, noisy sine and shuffled sine.
A separate sensitivity panel uses those three conditions at 1,000 rows and
fixed initialization 42 with data seeds 7319 through 7323.

Only training rows determine scaling and updates. Training uses rate 0.02,
a cap of 180 epochs, patience 25 and minimum improvement 0.00001 in normalized
validation MSE. Batch sizes 5, 50 and 500 give 14 updates per full epoch.
The shuffle seed starts at 42 and increments each epoch. Equal update budgets
control optimization effort, but batch noise still changes with dataset size.

The training mean, linear and quadratic regressions are always included.
Square-root regression is included for nonnegative domains, decided before
sampling. The lowest validation RMSE selects the reference among these
baselines. Each neural run keeps its own best validation checkpoint, including
epoch zero. No winning seed is picked. All candidates and references are
frozen before generating interpolation or extrapolation rows.

All errors use original Y units. RMSE gaps are validation or test RMSE minus
training RMSE for the same selected checkpoint. Positive gaps can indicate
overfitting but also vary with the sample and noise. R² uses each partition's
own mean in its denominator. Signal RMSE on noisy tasks compares predictions
with the underlying noise-free function. Fit time measures initialization
and fitting, excluding shared data preparation and final scoring.

## Results

The run on the M2 (Python 3.14.10, NumPy 2.5.5) completed 512 fits across
54 datasets. There were 222 NN-001 runs, 90 smaller-network runs and 200
baseline fits. No fit failed numerically. Of the neural runs, 88 stopped
early and 224 reached the 180-epoch limit. All rows in the recorded development
ledger matched the final results, including baseline choices. All 54 designs
had disjoint X values across the four partitions.

All 241 automated tests passed with warnings treated as errors, including
17 Stage 6 cases. The installed wheel reproduced all 19 fits for noisy sine
at 1,000 rows exactly apart from elapsed time. Both Stage 5 checkpoints
loaded and the original CLI commands ran without NumPy installed.

### Primary benchmark

Each row uses 1,000 observations and 150 extra right-side points. Neural
columns show medians over five initializations. The reference column gives
the validation-selected baseline and its independent interpolation RMSE.
The adjacent NN-001 test column uses exactly the same observations. Compare
errors **within** each row because target scales vary between functions.

| Dataset | Train RMSE | Validation RMSE | Test RMSE | Test R² | Reference test RMSE | NN-001 extrapolation RMSE |
|---|---:|---:|---:|---:|---|---:|
| Linear | 0.07942 | 0.08417 | 0.08435 | 0.9987 | Linear < 1e-14 | 0.6491 |
| Linear + noise | 0.2068 | 0.2095 | 0.2159 | 0.9912 | Linear 0.1881 | 0.6301 |
| Quadratic | 0.01326 | 0.01357 | 0.01436 | 0.9977 | Quadratic < 1e-14 | 0.5266 |
| Quadratic + noise | 0.03095 | 0.03175 | 0.03092 | 0.9896 | Quadratic 0.02822 | 0.5307 |
| Square root | 0.03207 | 0.02473 | 0.04282 | 0.9919 | Square root < 1e-14 | 0.06196 |
| Square root + noise | 0.05675 | 0.05466 | 0.06465 | 0.9816 | Square root 0.04706 | 0.07813 |
| Sine | 0.07422 | 0.07891 | 0.07766 | 0.9883 | Linear 0.4590 | 0.4516 |
| Sine + noise | 0.09976 | 0.1075 | 0.1045 | 0.9794 | Linear 0.4737 | 0.4256 |
| Cubic | 0.3155 | 0.3364 | 0.3392 | 0.9874 | Linear 1.2493 | 7.9358 |
| Cubic + noise | 0.4223 | 0.4561 | 0.4477 | 0.9785 | Linear 1.3216 | 7.8130 |
| Exponential | 0.5077 | 0.5849 | 0.4948 | 0.9987 | Quadratic 1.9290 | 39.755 |
| Exponential + noise | 1.3837 | 1.4744 | 1.3796 | 0.9899 | Quadratic 2.4805 | 39.676 |
| Independent noise | 0.9447 | 0.9470 | 0.9431 | −0.0127 | Square root 0.9411 | 0.9587 |
| Shuffled sine | 0.7021 | 0.6721 | 0.7179 | −0.0014 | Mean 0.7205 | 0.8168 |

**Predefined checks.** On clean quadratic, the worst test MAE over the five
initializations was 0.01083, below 0.05. Every run beat linear regression.
On clean sine, median interpolation RMSE improved by 83.1% over the selected
reference, exceeding the 20% target. Even the lowest test RMSE among all
mathematical candidates was 0.4583. This retrospective fact did not determine
the reference or training settings.

**Limits.** Matching mathematical regressions beat all five NN-001 fits on
linear, quadratic and square-root data, both clean and noisy. NN-001 beat
the selected reference in all five runs on each clean and noisy sine, cubic
and exponential condition. But even on clean exponential data, the direction
reversed outside the training interval. Neural RMSE rose to 39.755 on (4, 5],
above the quadratic reference's 34.37. The clean cubic error also grew from
0.339 to 7.936. Hidden tanh outputs are bounded, so this network with finite
weights cannot continue unbounded growth indefinitely.

### Capacity and overfitting

Entries are median test RMSE with the median paired gap (test minus training
RMSE) in parentheses. Medians of differences need not equal differences of
medians. A smaller gap can coincide with worse predictions through underfitting.

| Dataset | n | 13 parameters | 97 parameters | 321 parameters |
|---|---:|---:|---:|---:|
| Noisy quadratic | 100 | 0.03556 (+0.00111) | 0.03493 (+0.00355) | 0.03371 (+0.00390) |
| | 1,000 | 0.03602 (+0.00087) | 0.03104 (+0.00016) | 0.03092 (+0.00001) |
| | 10,000 | 0.03786 (+0.00123) | 0.03285 (+0.00075) | 0.03278 (+0.00064) |
| Noisy sine | 100 | 0.16094 (−0.00168) | 0.11895 (+0.02208) | 0.11703 (+0.01914) |
| | 1,000 | 0.15924 (+0.00882) | 0.11094 (+0.00530) | 0.10445 (+0.00469) |
| | 10,000 | 0.15645 (+0.00292) | 0.11022 (+0.00328) | 0.10335 (+0.00222) |
| Shuffled sine | 100 | 0.69714 (+0.08556) | 0.71311 (+0.10993) | 0.74332 (+0.14569) |
| | 1,000 | 0.72037 (+0.01767) | 0.71976 (+0.01846) | 0.71793 (+0.01618) |
| | 10,000 | 0.69912 (−0.00773) | 0.69894 (−0.00744) | 0.69901 (−0.00764) |

The clearest overfitting signal was shuffled sine at 100 rows. Increasing
capacity from 13 to 321 parameters lowered median training RMSE from 0.612
to 0.599 while raising test error from 0.697 to 0.743. That gap shrank at
larger sizes. On noisy sine, the larger network instead reduced test error.
Depth and width both differ in the shallow comparison.

At 1,000 rows NN-001 narrowly beat the training mean in four of five shuffled
runs, yet all five test R² values were negative. Across all three sizes, only
one of 15 primary runs for each control had positive test R². The highest
was 0.00149 for pure noise and 0.0000352 for shuffled sine. These results
show no consistent useful predictive signal on the controls.

### Stability and cost

At 1,000 rows, changing initialization alone gave these interpolation RMSE
ranges and sample standard deviations across five runs.

| Condition | Min–max | Sample SD |
|---|---:|---:|
| Clean quadratic | 0.01271–0.01568 | 0.00118 |
| Clean sine | 0.06418–0.10081 | 0.01528 |
| Clean cubic | 0.32658–0.41187 | 0.04237 |
| Clean exponential | 0.41092–0.99702 | 0.24291 |

With initialization fixed at 42 and five independent data draws, the test
R² range was 0.9855–0.9896 for noisy quadratic, 0.9664–0.9732 for noisy sine
and −0.0275–0.0026 for shuffled sine. This checks sensitivity to the particular
sample separately from seed-to-seed optimization variability.

The 512 recorded fit times sum to 137.66 seconds. Median NN-001 fit times in
the main panel were 0.250, 0.366 and 1.152 seconds at 100, 1,000 and 10,000
rows respectively. They are observations from one machine under local load.

## Interpretation

The results support nonlinear approximation that generalizes to independently
sampled inputs **inside these domains**. Validation selected the checkpoints.
Only separate test observations provide evidence about interpolation. The
extrapolation measurements address a different distribution and expose large
failures. There is no evidence here of symbolic formula recovery, mathematical
understanding or broad transfer to other tasks.

The five initializations share one primary test set per condition. They are
not five independent dataset replications. The 100-row studies have only 15
interpolation observations. The additional data draws cover three conditions
only. Sampling is synthetic, one-dimensional and uniform. No field data or
multivariate problems were evaluated. Do not tune against these test scores.
New decisions informed by this study require new test streams.

## Reproduce

Install the neural and test extras as described in the README. From the repo
root, choose a fresh directory and run the frozen protocol.

```sh
.venv/bin/python -W error -c 'from pathlib import Path; from ai_rd.stage6 import run; run(Path("artifacts/stage6-replay"))'
```

The [committed summary](stage6-summary.csv) has 60 primary conditions, one
per architecture, law, noise setting and size. Numeric performance columns
are medians over initialization seeds unless marked min, max or SD. The wins
column counts seeds with lower test RMSE than the validation-selected
reference. Empty square-root scores indicate a domain containing negatives.

The local results folder contains protocol.json, the pre-evaluation
development.json ledger, failures.json, all 512 individual results in
results.csv and summary.csv. Timing varies. NN-001 appears as NN001,
the 97-parameter control as Compact and the 13-parameter control as Shallow.
