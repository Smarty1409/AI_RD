# FRIDAY · Stage 7 comparative protocol

This study compares the unchanged 321-parameter NN-001 with the training
mean (1 parameter), linear (2), quadratic (3) and square-root (2) regression.
Square-root eligibility is decided from the declared domain before data
generation. Every model receives the same training rows within each trial.
The question is which model to choose before seeing independent outcomes.

## Frozen design

The primary comparison uses 12 new independent data replications in each
of 60 conditions. There are 720 datasets. No Stage 6 evaluation rows or
initialization sweeps enter the estimates. The neural initialization and
first shuffle seed are fixed at 42 to measure variation across data draws.
These results are conditional on this training recipe.

| Law | Domain | Standard σ | High σ |
|---|---|---:|---:|
| 1 + 2x | [0, 4] | 0.20 | 0.60 |
| x² | [−1, 1] | 0.03 | 0.09 |
| √x | [0, 4] | 0.05 | 0.15 |
| sin(x) | [0, 2π] | 0.07 | 0.21 |
| x³ | [−2, 2] | 0.30 | 0.90 |
| exp(x) | [0, 4] | 1.40 | 4.20 |

Each law has clean, standard and high noise conditions (levels 0, 1 and 3).
Gaussian errors are independent across observations and paired across
noise levels within a draw. Two additional controls on [0, 2π] use
standard Gaussian targets independent of X and sine labels shuffled separately
within each partition. Their level codes are 1 and 0 respectively.

- Sizes 100, 1,000 and 10,000 allocate 70% to training, 15% to validation
  and 15% to independent in-range testing. Another 15% of the nominal size
  measures right-side extrapolation up to 25% of the training span beyond
  its maximum. Training includes both endpoints. Other inputs are uniform.
- Data seed = 770000 + 100 × law index + replication ID (1–12). Law indices
  follow the table starting at 0, followed by the two controls. Size and
  partition IDs also enter the seed sequence. Input, noise and permutation
  generators have separate streams. Noise levels use paired X and noise
  draws within replication. The controls each have only one condition.
- The same Stage 6 NN-001 configuration uses Xavier initialization, two
  16-unit tanh layers, linear output, learning rate 0.02 and batch sizes
  5, 50 and 500 for 14 updates per epoch. The 180-epoch cap, patience 25
  and minimum improvement 0.00001 apply to normalized validation MSE.
  The lowest validation MSE checkpoint is restored. Epoch zero is eligible.
- Training alone determines both scalers and gradient updates. The first
  process generates only development partitions. It writes model parameters,
  training and validation errors, settings and locked choices to disk before
  closing the ledger. A separate scoring process checks the ledger digest
  and design completeness before creating either evaluation partition.
  It performs no optimization or reselection. The same choices are scored
  in both regimes. The hindsight minimum measures selection regret only.

## Decision rules

These thresholds were fixed before final scoring. They express engineering
preferences, not a statistical equivalence test.

1. **Validation** chooses minimum validation RMSE among all candidates.
2. **Simple** applies the same rule only to the mathematical baselines.
3. **Economy** keeps the validation choice if no closed-form fit is within
   2% of the lowest validation RMSE. Otherwise it uses the closed-form tier.
   Within the 2% band, it favors the fewest parameters among fits also within
   1% of the best closed-form RMSE. Remaining ties use error then model name.

A numerical tolerance of 10⁻¹² × training target population SD allows for
floating-point noise. Minimum-error ties prefer fewer parameters then name.
The cost tier captures the expense of iterative fitting. Actual fit times
are reported separately so scheduler noise cannot change model choice.
All models must be fitted for these comparisons. Time attributed to a
selected candidate is its standalone fit time, not the cost of the entire search.

## Metrics and uncertainty

- MAE, RMSE and R² are recorded separately for train, validation, interpolation
  and extrapolation. The RMSE gap subtracts training RMSE from the specified
  partition RMSE. A negative gap is possible with finite samples. Each R²
  uses that partition's own mean. Out-of-range R² can be very negative on
  a narrow interval. Compare target-unit errors within a law.
- Fit seconds include neural normalization, initialization, optimization,
  validation and checkpoint selection. They exclude data generation,
  external metric reporting and disk writes. Times are local observations.
- The paired advantage is validation-selected simple baseline RMSE minus
  NN-001 RMSE on the **same** draw. Positive favors NN-001. No seed or
  candidate is chosen using the independent comparison.
- Exact agreement means the selected model's RMSE matches the lowest observed
  assessment RMSE within numerical tolerance. Near agreement allows 2% plus
  that tolerance. Regret is the selected RMSE minus the hindsight minimum.
  Normalized regret divides by training target SD to compare different units.
- Each model and paired comparison reports mean, median, sample SD and a
  pointwise 95% percentile bootstrap interval for the **mean**. Resample the
  12 dataset IDs with replacement 10,000 times (seed 907). For policy summaries,
  first average all 60 conditions within each ID, then resample those 12 blocks.
  This weights conditions equally and preserves cross-level dependence.
  Reported policy medians and SDs are over these block averages.

Intervals based on 12 draws are approximate. There is no correction for
multiple comparisons. Treat the results as conditional, exploratory evidence.
One-dimensional uniform designs, fixed initialization, Gaussian errors and
one-sided extensions do not represent arbitrary future datasets. The held-out
sets have now been used for assessment. Use fresh draws to test any new policy.

## Reproduction and independent audit

From the repository root with the neural and test extras installed, run the
following in order. The first command requires a fresh directory. Use a
distinct path to retain prior results.

```sh
.venv/bin/python -W error -c 'from pathlib import Path; from ai_rd.stage7 import freeze; freeze(Path("artifacts/friday-stage7-replay"))'
.venv/bin/python -W error -c 'from pathlib import Path; from ai_rd.stage7_report import evaluate; evaluate(Path("artifacts/friday-stage7-replay"))'
.venv/bin/python -W error scripts/verify_stage7.py artifacts/friday-stage7-replay
.venv/bin/python -W error scripts/render_stage7.py artifacts/friday-stage7-replay
.venv/bin/python -m pytest -q -W error
```

The verifier uses NumPy and the saved records without importing the AI_RD
package. It reconstructs the four partitions, checks group separation,
training scalers and regression residual orthogonality, recomputes neural
outputs from saved weights and checks the recorded choices. It independently
recalculates the scores, grouped summaries and intervals using bootstrap
multiplicities. This is a separate implementation check, not an external
peer review or a replication on a different machine.
