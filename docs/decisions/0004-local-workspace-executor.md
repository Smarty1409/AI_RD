# ADR 0004 — A local, independently checked workspace action

**Architecture v0.3 · Stage 9**

## Context

The first assistant action must work offline with a small, testable permission
boundary. Existing research operations and experiments must keep working.
Only the Mac executor is authorized for implementation in this stage.

## Decision

Keep `src/friday` separate from `src/ai_rd`. Use Python's standard library,
one synchronous task at a time and a private SQLite journal on the Mac.
The deterministic parser accepts one intent. No model, remote service,
microphone, network listener or peer can supply authority. The executor
independently checks the tool, folder, OS account and live grant before
acting and again before recording success.

The grant is tied to the fixed action and the source checkout's canonical
location, owner, filesystem device and inode. Regranting creates a new
generation. Existing work cannot use a replacement grant. Authorization
does not follow the current working directory or accept arbitrary paths.
The console user's real and effective UIDs must agree and be non-root.
The private database uses mode 0600 in an owner-only 0700 directory.
Identity denials before opening the journal produce a generic local system
log notice. The journal records task transitions and permission decisions
without retaining command text, environment variables or diagnostic output.

Authenticate the installed app with Apple's code signature verifier and
the expected bundle identifier and publisher. Invoke the fixed VS Code
launcher using a restricted environment, a separate user data directory,
extensions disabled and a literal folder argument. Use the
[VS Code CLI](https://code.visualstudio.com/docs/configure/command-line)
diagnostics to check both a live window with the expected root path and
matching workspace folder statistics. Ignore the echoed command line.

Keep the execution lock separate from the database so a second local
process can cancel or revoke. Record a durable active task before dispatch.
After a crash, the next status check or run that acquires the lock marks
the abandoned task unknown. Never replay a launch automatically.

## Consequences and limits

- The trust boundary is the local user account. A process already running
  with that user's privileges can invoke the CLI or alter the user's
  files. The audit journal is local and mutable. This design supplies no
  remote identity, authentication or cross-device grants.
- Each future device executor must authenticate its own callers, validate
  scope, check local revocation, enforce cancellation and timeout, verify
  effects and retain its own audit events. A coordinator or a language
  model cannot override a local denial.
- A dedicated profile isolates editor settings. It lacks the user's
  normal extensions and preferences. Diagnostic wording may change with
  VS Code versions. Missing evidence must fail closed. The observed
  postcondition is an open workspace, including an already-open one.
  Focus, project trust and project build success are outside this check.
- After dispatch, cancellation stops further work. It cannot undo an
  already-opened window. The executor leaves user applications intact.
- The 8 GB combined memory figure is a benchmark target. Measure the
  coordinator, speech and language processes together when those workloads
  exist, including concurrent load, memory pressure and swap. A single
  launcher measurement cannot establish platform capacity.
