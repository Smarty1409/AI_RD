# FRIDAY · Open the registered AI_RD workspace

Stage 9 implements one offline action on macOS. It accepts a short list of
deterministic command forms. A language model is unnecessary. The other
devices, conversation, browser control and voice are outside this stage.

## Use

Run from the owner-controlled `AI_RD` source checkout with an editable
installation. The current local environment has both `friday` and `ai-rd`.
The equivalent module invocation is `.venv/bin/python -m friday`. The
expected application is `/Applications/Visual Studio Code.app`. The first
grant authorizes only this checkout for this action.

```sh
.venv/bin/friday status
.venv/bin/friday grant
.venv/bin/friday run "Open AI_RD in VS Code" --dry-run
.venv/bin/friday run "FRIDAY, open VS Code and my AI_RD project." --timeout 20
.venv/bin/friday status
.venv/bin/friday revoke
```

The preview checks the account, grant, workspace, signed application and
existing profile. It opens no editor window. `run` prints a task ID before
the slow checks. Press Ctrl-C or use `.venv/bin/friday cancel TASK_ID`
in another terminal. Substitute the printed ID. A cancellation request
is acknowledged separately from its final outcome. Revocation invalidates
active work and future requests until the next explicit grant.

The default deadline is 20 seconds. Use a positive timeout up to 120
seconds. Checks are cooperative and allow a short interval for polling
and cleanup. Exit codes are 0 for a completed operation, 1 for a denial,
failure or uncertain outcome, 2 for CLI usage, 124 for deadline expiry
and 130 for cancellation. Only `succeeded` means the workspace was verified.
After a timeout or interruption during dispatch, check VS Code before
retrying. An editor may already have opened.

## What stays on the Mac

`~/Library/Application Support/FRIDAY/` contains the private task database,
an execution lock and a dedicated `vscode/` profile. The editor can retain
its own history and settings there. FRIDAY's status command lists the
latest 25 events in UTC. Revocation leaves the audit history intact.
No assistant service starts at login. The executor needs no external API.
VS Code itself remains a separate application with its own OS permissions.

The exact registered folder and its identity are checked again before use.
A moved or replaced checkout requires a new grant. A group- or world-writable
root, altered editor profile or missing application will block execution.
Use [ADR 0004](decisions/0004-local-workspace-executor.md) for details.

## Acceptance run

On the Apple M2 Mac with 16 GiB unified memory and VS Code 1.151.1,
`.venv/bin/python -W error -m pytest -q` passed **380 tests**, including
330 existing tests and 50 Stage 9 cases.

| Check | Actual outcome |
|---|---|
| Live registered workspace | Verified a running VS Code window with the expected home-relative root and the AI_RD folder in workspace diagnostics. |
| Live dry run and permission checks | Denied without a grant. Preview passed after granting. Revocation blocked the next run. |
| Live negative requests | Denied an ambiguous request and an unrelated path. |
| Live timeout, Ctrl-C and second-process cancellation | Exited 124, 130 and 130 respectively. Cancellation during verification explicitly reported an unverified outcome. |
| Live revocation during work | Recorded revoked and stopped. The test permission was revoked at the end. |
| Controlled test doubles and fixtures | Exercised a missing app, rejected signature, launcher failures, forged proposals, stale grants, workspace substitution, interrupted phases, concurrent runs, crash recovery and missing or mismatched evidence. |

The first live attempt caught a profile migration. VS Code changed
`extensions.autoUpdate` from `false` to `"off"`. The executor now uses
the observed form and checks existing settings during preview.

One repeat invocation with VS Code already open took 3.57 seconds.
`/usr/bin/time -l` reported 84,951,040 bytes maximum resident set size
for that invocation. This excludes the full cost of an independently running
editor and future intelligence components. The combined 8 GB target remains
unmeasured. No cross-device or language-model behavior was tested.
