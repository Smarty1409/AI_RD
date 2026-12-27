# ADR 0006 — Owner-controlled personal memory

**Architecture v0.3 · Stage 11**

## Context

The task journal already uses an owner-private SQLite database. A prior
action is evidence of work, while a personal preference is a user assertion.
Neither supplies permission for future execution.

## Decision

Add two tables to the existing local database. `memory_access` binds a
read or write grant to the authenticated owner, checkout and grant generation.
`memories` holds typed records scoped to that owner and checkout. Existing
events stay intact. No migration infers personal facts from past activity.

- `memory.py` handles persistence, validation and lexical ranking. The
  read-only `MemoryReader` interface exposes scoped retrieval. Its caller
  cannot select another owner. The local `Memory` service handles mutations.
  Neither requires a model or a network.
- `recall.py` resolves explicit personal references and temporary context.
  `memory_cli.py` handles explicit owner commands. Stored values are
  catalog identifiers, never executable text. The language model cannot
  write memory, issue grants or receive the memory database as context.
- `Workflow` still constructs the canonical Stage 10 steps. Memory references
  are bound to their current revisions and grant generation. Check them
  before preview completion, between steps and before a successful outcome.
  If a reference expires or changes, stop and require a fresh request.
  A memory-based plan never enters the automatic retry path.
- When write access remains valid from preview through success, update one
  aggregate history record per ordered step sequence in the transaction
  that records success. Retain the count and last completion time. A failed
  or canceled plan contributes nothing to this history.

SQLite uniqueness and immediate write transactions serialize conflicting
updates. A correction replaces its current revision atomically. Revision
identifiers increase even when a deleted name is reused. A second writer
holding a stale revision must inspect the current record again. The
memory change and its redacted audit event commit together.

## Consequences

The catalog is small enough to rank using standard-library code and SQL.
Confirmed registrations and observations are searchable. Only exact,
supported references can influence a plan. A future device interface must
authenticate its caller and apply device-specific authorization before
using the reader. The current deployment has no peer or remote access.

The local OS account remains the trust boundary. The database is private
to the user and has no application-level encryption. Memory references
and expiry checks protect ordinary workflows. They cannot secure a
compromised account or a modified application. A moved checkout can leave
records outside its new scope. Inspect or forget records before migration.
The audit log and personal memory have separate deletion semantics.
