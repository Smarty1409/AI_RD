# ADR 0003 — Freeze a selected FRIDAY model before CLI evaluation

**Implemented in Stage 8 under Architecture v0.2**

## Context

The research lifecycle can save intermediate NN-001 training snapshots.
The CLI also needs to carry a selected regression or constant model, its
column schema and enough information to reject reused development inputs.

## Decision

Keep the Python training snapshot API intact. Use a versioned JSON
inference file for all five candidate families. Save only the selected
parameters, plus configuration, development scores, training range,
runtime versions, data fingerprints and grouped input digests. Fit and
select through the same candidate functions as Stage 7.

The CLI reads distinct training and validation files. A separate invocation
loads the frozen winner and a test file. Exact binary64 X values define
groups, with both signed zeros in one group. Refuse overlap even if the
target, filename, ordering or numeric spelling has changed.

Before publishing a new file, flush and synchronize a temporary file in
the destination directory. Read it through the regular loader and validate
the schema and SHA-256 checksum. Create the destination using a hard link
so an existing path cannot be replaced in a race. Remove the temporary name.

## Consequences

The model file supports offline prediction without the original CSVs.
It requires a filesystem supporting hard links. The checksum detects
accidental damage. Anyone with write access can recompute it, so it cannot
establish who produced a model. Low-entropy input hashes may be guessable.
Protect files like other local research data.

This workflow cannot establish independence across subjects, adjacent
time samples or separate experiments. Users must reserve fresh test data
for new decisions. The original one-file regression command retains
[its existing split and domain conventions](0002-regression-evaluation.md).
