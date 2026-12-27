# AI_RD v0.2.0 verification

The original 52 tests passed at `df1a3a9` on the M2 Mac with Python 3.14.10.
After the fixes all 67 automated tests passed, including 15 new cases.
Run the permanent tests with `.venv/bin/python -m pytest -q`. Separately,
39 CLI checks passed against a clean, locally installed wheel. These covered
both commands, help, text and JSON reports, logging, options and invalid input.

## Numerical and split checks

- The calculation for targets `[1e16, 1e16 + 2]` and predictions `[1e16, 1e16]`
  returned R² = 0 instead of −1. Population standard deviation now avoids
  centering on a mean rounded to the first observation.
- An exact line with a large target offset missed representable predictions
  by 2. The model now retains the rounding remainder of its intercept.
- Scaled calculations avoid intermediate overflow for large input differences,
  target projections and residual norms. Unrepresentable R² no longer prevents
  a finite RMSE comparison. Nonzero inputs that underflow to zero are rejected.
- A separate 80-digit decimal least-squares calculation checked 1,800 predictions
  from 450 noisy fits. Maximum absolute discrepancy was below 4 × 10⁻¹⁵.
  For reproduction, use one Python random generator seeded with 809. For each
  of 150 datasets draw 20 uniform inputs in [0.01, 5], then 20 Gaussian targets
  with mean 1 and standard deviation 3. Solve the normal equations in decimal
  for each family and compare predictions at 0, 1.1, 3.2 and 5.8.
- In 1,000 split checks with repeated X values, every row belonged to exactly
  one partition, no X group crossed partitions and reversing row order preserved
  membership. Tests also trace training rows and perturb held-out targets.
  The input domain of the whole file determines square-root eligibility.
  Only training rows determine fit parameters. Validation picks the winner.

## Synthetic trials

Each row summarizes 50 comparisons. For seed `s` from 0 through 49, use
`x = 4*i/(n-1)` for `i` from 0 through `n-1`. Add independent Gaussian noise
from `random.Random(3000+s).gauss(0, σ)` using one generator per dataset.
Pass `s` as the split seed. Each dataset has 80 rows except the weak curve
with 20. Counts are selections, not probabilities of identifying the true law.

| Generating function | σ | Linear | Square-root | Quadratic | Median test R² |
|---|---:|---:|---:|---:|---:|
| 1 + 3x | 0 | 50 | 0 | 0 | 1.000 |
| 2 + x − 0.5x² | 0 | 0 | 0 | 50 | 1.000 |
| 1 + 2√x | 0 | 0 | 50 | 0 | 1.000 |
| 1 + 3x | 0.25 | 27 | 0 | 23 | 0.995 |
| 2 + x − 0.5x² | 0.25 | 0 | 0 | 50 | 0.967 |
| 1 + 2√x | 0.25 | 3 | 36 | 11 | 0.925 |
| 1 + x + 0.01x² | 0.5 | 26 | 12 | 12 | 0.743 |
| sin(πx) | 0 | 25 | 22 | 3 | 0.060 |
| (x − 2)³ | 0 | 11 | 35 | 4 | 0.851 |
| exp(x) | 0 | 0 | 0 | 50 | 0.979 |
| Pure noise | 1 | 12 | 18 | 20 | −0.096 |

The comparison always picks an eligible fit when one can be scored. On noise
alone the median test R² was negative. A higher score can also conceal a wrong
relationship. With seed 42 on exp(x), the quadratic had test R² of 0.968 on
the sampled domain. At x = 6 it predicted 129.71 versus 403.43, flagged as
extrapolation. The system does not assess whether all candidates are inadequate.
