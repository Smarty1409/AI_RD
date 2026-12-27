# FRIDAY · Choosing between NN-001 and simpler models

**Stage 7 finding.** Within the sampled range, a matching mathematical
model usually beat NN-001 at much lower fitting cost. NN-001 consistently
improved sine and cubic predictions and usually improved exponential
predictions. The exponential result reversed outside the training range.
Even an extrapolation win could leave errors too large for practical use.

The [protocol and replay instructions](stage7-protocol.md) describe the
frozen design. The full results include [per-model statistics](stage7-statistics.csv),
[paired RMSE differences](stage7-paired.csv) and [selection reliability](stage7-policies.csv).
Open `artifacts/friday-stage7/report.html` locally to explore each comparison.

## Evidence from independent observations

We ran 60 conditions with 12 independent dataset draws per condition,
for 720 trials. Each signal used three sizes (100, 1,000, 10,000) and
three noise levels. Gaussian noise and shuffled sine labels were controls.
Within a draw, the noise levels share inputs and underlying noise samples.
The unchanged 321-parameter network used one fixed initialization. We
fitted the mean, linear and quadratic baselines everywhere, and square-root
regression on nonnegative domains.

The table counts trials where NN-001 achieved lower held-out RMSE than
the **baseline chosen by validation RMSE**. Each trial uses the same fitted
models and locked choices in both columns. The last column counts in-range
conditions whose paired 95% interval excludes zero, by direction.

| Relationship | In-range wins | Right-side wins | Conditions favoring NN-001 / baseline / inconclusive |
|---|---:|---:|---:|
| Linear | 9/108 | 2/108 | 0 / 8 / 1 |
| Quadratic | 4/108 | 0/108 | 0 / 9 / 0 |
| Square root | 8/108 | 10/108 | 0 / 8 / 1 |
| Sine | 108/108 | 108/108 | 9 / 0 / 0 |
| Cubic | 105/108 | 105/108 | 9 / 0 / 0 |
| Exponential | 98/108 | 0/108 | 8 / 0 / 1 |
| Gaussian noise | 13/36 | 18/36 | 0 / 1 / 2 |
| Shuffled sine | 19/36 | 19/36 | 0 / 0 / 3 |

For example, at 1,000 observations with standard sine noise (σ = 0.07),
the paired mean reduction in test RMSE was 0.32291 [0.31211, 0.33323].
The following statistics use the same 12 draws. Gap is test RMSE minus
training RMSE. Values are means unless indicated.

| Model | Parameters | Fit ms | Train RMSE | Val. RMSE | Test MAE | Test RMSE | Test R² | Gap |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Mean | 1 | 0.0036 | 0.7083 | 0.6961 | 0.6273 | 0.7017 | −0.0106 | −0.0066 |
| Linear | 2 | 0.597 | 0.4504 | 0.4462 | 0.3888 | 0.4443 | 0.5936 | −0.0061 |
| Quadratic | 3 | 0.711 | 0.4498 | 0.4476 | 0.3885 | 0.4451 | 0.5922 | −0.0047 |
| Square root | 2 | 0.601 | 0.4980 | 0.4962 | 0.4270 | 0.4899 | 0.5057 | −0.0081 |
| NN-001 | 321 | 378.6 | 0.1206 | 0.1208 | 0.1008 | 0.1221 | 0.9693 | +0.0015 |

| Test RMSE | Median | Sample SD | 95% interval for mean |
|---|---:|---:|---:|
| Mean | 0.7014 | 0.0171 | 0.6934–0.7115 |
| Linear | 0.4515 | 0.0196 | 0.4335–0.4544 |
| Quadratic | 0.4525 | 0.0195 | 0.4343–0.4551 |
| Square root | 0.4967 | 0.0213 | 0.4780–0.5009 |
| NN-001 | 0.1214 | 0.0045 | 0.1196–0.1245 |

## How well did validation select a model?

The validation rule minimizes validation RMSE. The economy rule gives
closed-form fits priority within 2% of that minimum, then prefers fewer
parameters within 1% of the best eligible closed-form fit while retaining
the 2% limit. The baselines-only rule excludes NN-001.

Each row covers 720 choices. Exact means matching the lowest observed
assessment RMSE within numerical tolerance. Regret is the average excess
RMSE over that minimum, divided per trial by the training target SD.
The minimum is available only after scoring. It can vary with the finite
test sample.

| Assessment | Rule | Exact | Exact rate [95% interval] | Within 2% | Normalized regret |
|---|---|---:|---:|---:|---:|
| In range | Validation | 585 | 81.25% [78.33, 84.03] | 91.25% | 0.00362 |
| In range | Economy | 589 | 81.81% [79.86, 83.75] | 92.36% | 0.00307 |
| In range | Baselines only | 303 | 42.08% [39.72, 44.44] | 53.61% | 0.10549 |
| Right side | Validation | 464 | 64.44% [62.36, 66.53] | 71.39% | 0.12094 |
| Right side | Economy | 483 | 67.08% [65.83, 68.33] | 73.06% | 0.10580 |
| Right side | Baselines only | 394 | 54.72% [50.00, 58.33] | 62.22% | 0.39031 |

**Cost and uncertainty.** Economy retained NN-001 in 358 trials versus
429 for validation. Average selected parameter count fell from 192.23 to
160.69 and mean standalone fit time from 294 to 276 ms. All candidates
were trained to compare them, so this did not save search time. The
observed increase in exact in-range agreement was 0.56 percentage points.
An exploratory paired interval [−1.39, +2.50] includes zero. We computed it
by subtracting validation from economy within each replication block
before applying the same bootstrap as for the policy table.

At 100, 1,000 and 10,000 observations, validation got within 2% of the
in-range minimum on 181, 236 and 240 of 240 trials respectively. Economy
did so on 185, 240 and 240. A near tie often matters less than which
candidate finishes first.

## Where selection failed

- **Small, noisy samples.** On square-root data with 100 observations,
  high noise and seed 770203, validation slightly favored NN-001 over
  square-root regression (0.1853 vs 0.1871 RMSE). Independent test RMSE was
  0.2037 vs 0.1237. Quadratic regression scored 0.1146. With just 15
  validation points, small differences can reverse. All three inconclusive
  signal comparisons in the first table occurred at 100 with high noise.
- **False positives.** Validation chose NN-001 on 62 of 72 control trials.
  Economy chose it on 10. Mean test R² for NN-001 was negative at every size
  for both controls. Repeated checkpoint selection on validation data gives
  the network more opportunities to match random variation. No control
  condition provided a positive paired interval for NN-001 in range.
- **Extrapolation.** On clean exponential data at 1,000 observations,
  the paired RMSE advantage changed from +1.261 [1.222, 1.297] in range to
  −4.911 [−5.218, −4.620] beyond it. The quadratic baseline beat NN-001
  on all 108 exponential extensions. Bounded tanh features cannot sustain
  unbounded growth indefinitely. Neither candidate represents the true
  exponential law.
- **Poor absolute accuracy despite a win.** On clean sine and cubic data
  at 1,000 observations, mean NN-001 RMSE increased from 0.098 to 0.585
  and from 0.386 to 8.259 respectively outside the interval. Mean extrapolation
  R² was −2.62 and −1.28. Outperforming the other candidates gave little
  assurance of useful predictions.

## Engineering recommendation

Use the economy rule as a starting point for comparable **in-range**
tasks. The thresholds express a preference for cheaper, smaller models.
This experiment leaves FRIDAY's existing CSV comparison behavior unchanged.

| Candidate | When to prefer it |
|---|---|
| Training mean | No repeatable improvement over a constant, especially on noisy controls. |
| Linear | A roughly constant slope and competitive validation error. |
| Quadratic | A stable bend or turning point that linear regression misses. |
| Square root | Nonnegative inputs with a steep initial rise and diminishing slope. |
| NN-001 | A clear, repeatable in-range advantage over the available formulas, with an acceptable fitting budget. |

For predictions beyond the observed domain, require evidence from
validation data that mimic the intended extension and check absolute
error against an application tolerance. Until then, flag out-of-range
predictions as unverified. Any changed rule needs fresh independent data.

## Verification and limits

The development process saved training-only scalers, fitted parameters,
validation scores and all choices before generating either assessment
partition. The frozen development ledger has SHA-256 digest
`39c34630a0d8a683cd773fba4eb05e162214b6ff225df26d6de3ed16facdd0e5`.
The separate audit reconstructed all predictions and metrics from that
ledger without importing AI_RD, including 4,320 policy outcomes and
4,668 aggregate rows. All 253 automated tests passed with warnings treated
as errors. Browser checks exercised all 120 interactive report views.

There were 3,384 successful fits and zero numerical failures. Of 720 neural
fits, 194 stopped early and 526 reached the epoch cap. Total measured
fitting time was 398.34 seconds, including 394.05 seconds for NN-001
(arm64, Python 3.14.10, NumPy 2.5.5). Timings depend on local load.
The raw ledger, individual scores, choices and HTML remain under
`artifacts/friday-stage7/` in the local workspace.

The intervals are pointwise percentile bootstrap estimates from 12
independent draws per condition. Policy intervals resample 12 complete
blocks to preserve pairing. There is no multiple-comparison correction.
Results depend on the synthetic mix, fixed initialization, one-dimensional
inputs, selected baseline family and one-sided extrapolation distance.
These measurements support claims about approximation on this panel only.
