# ADR 0001 — Local inspection of paired measurements

**Accepted for Phase 1 under Architecture v0.2**

## Context

Before comparing mathematical and learned models, AI_RD needs a repeatable
way to read the same input and target observations in the same order.
The initial workload fits in memory on a 16 GB M2 Mac.

## Decision

Keep a single Python package. In `ai_rd.analysis`, `load_pairs` validates two
named columns and preserves row order. `inspect_csv` returns a typed summary.
Only the CLI parses flags, chooses output format, logs progress and maps errors
to exit codes. Flags are the entire configuration for this command.

Use the standard library at runtime. A dataframe library would add installation
cost for two columns. A service or database would introduce state before there
is an experiment to persist. Use pytest as a development dependency.

## Consequences

The numerical code can be tested independently or reused by a future fitting
command. Invalid observations fail the whole inspection so competing models
cannot silently receive different samples. Reports describe the supplied data.
Future fitting must separate held-out data before learning any preprocessing
parameters. Revisit storage and numerical dependencies when training or larger
datasets require them.
