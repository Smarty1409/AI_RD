# ADR 0002 — Select mathematical models before testing

**Accepted for v0.2.0 under Architecture v0.2**

## Context

The first comparison needs an independent estimate of prediction error.
Ranking candidates using the same targets used for final evaluation would
reward selection on those observations. Repeated measurements at the same
input can also make a random row split misleading.

## Decision

Shuffle sorted distinct X values with a local seeded generator. Reserve
`max(1, round(0.15 * distinct_count))` groups each for test and validation,
in that order. Use the remaining groups for training. The full input domain
sets square-root eligibility. Targets play no role in grouping or eligibility.

Fit each candidate using only the training rows. Center its feature at the
training mean and scale by its largest absolute deviation. If that deviation
overflows, center at zero and use the largest training magnitude. Scale targets
by a power of two during fitting and restore their units before scoring. For quadratic
regression, remove the projection of z² onto the intercept and z before
fitting the residual. Reject a numerically degenerate quadratic term.
This keeps the one-input solvers in the Python standard library.

Compare validation RMSE in linear, square-root, quadratic order. Replace the
leader only if the improvement exceeds 10⁻¹² times the training target
population standard deviation. Score the unchanged winner once on the test
partition. Use that same fit for requested predictions.

## Consequences

Selection and testing are separate. Small samples give unstable estimates.
Measurements are weighted by row, so replicated inputs have more influence.
The split assumes independent input groups and does not account for time
or subjects. Revisit the split for dependent observations and the solver
for multiple predictors. Retain fresh data for later research decisions
informed by these test results.
