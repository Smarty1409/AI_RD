# ADR 0011 — Supervise one local FRIDAY worker

## Decision

Each launch of the native app starts one Python child. The AppKit delegate
owns a serial supervisor. Window reopen and application activation reuse it.
Closing the last window keeps the menu bar app and worker alive. The CLI
remains independent. This increment exposes only the lifecycle operations
of [IPC v1](0010-private-swift-python-ipc.md).

## Startup and trust

Build from a reviewed checkout. The development bundle binds the absolute
checkout location, approved launcher and Python host, exact virtual
environment configuration, editable marker, worker identity, selected
Python sources and framework library digest. The bootstrap and manifest
are sealed into the locally signed bundle. The regular and verification
bundles have separate fixed paths. The Swift process uses Security and
CryptoKit to verify signatures and hashes before launching Python.
The local interpreter symlinks must resolve to the expected PSF 3.14
installation. Unexpected source ownership, group or world write access,
redirected source paths and changed files fail closed.

Launch with the explicit virtual environment interpreter, isolated flags
`-I -S -B`, working directory `/` and only a fixed PATH supplied by Swift.
The child checks its environment, flags, prefixes, interpreter and standard
library search path again. It rechecks the editable marker as data. It
imports the registered project modules from the exact bytes it validated,
without adding the project to the import search path or consulting project
bytecode caches. No package installation, shell dispatch, interpreter
discovery, workspace scanning or executable .pth hooks run at startup.

The inherited pipes connect the app directly to `friday.worker`. Loading
the existing IPC, workflow, executor and research dependencies must succeed
before Python can answer hello. Conversation submissions and permission
requests are denied. No workflow instance, personal store, execution grant,
tool call or audio engine is opened. No plan or action is queued.

## Liveness and shutdown

- The app reports worker Ready only after the v1 session handshake and
  the first matching pong. Subsequent pings run every two seconds. Each
  frame transfer has a three-second deadline. An idle Python reader times
  out after 20 seconds. Pipe EOF also ends the child if the parent dies.
- An IPC violation, identity mismatch or failed installation validation
  ends the attempt without automatic retries. For a crash, transport loss
  or timeout, close the old client, dispose of all pending and preview
  state, and reap the old worker before reconnecting. There are at most
  two restarts per app launch with 0.5 and 2 second backoffs. A successful
  ping does not replenish this budget. Only a fresh handshake and health
  check are sent on reconnect. Interrupted work is never replayed.
- Quit blocks new dispatch locally, sends shutdown and closes the pipes.
  Allow 600 ms for normal exit, then request termination, then force exit
  after another 250 ms if necessary. Wait up to one further second for
  reaping. A failed reap prevents starting a replacement. AppKit completes
  deferred termination through its run loop, including during a signal
  handler's nested event loop.
- Emergency Stop latches synchronously in Swift, invalidates readiness,
  prevents further launches and signals the owned process directly. A
  stalled read cannot hold the stop control. Pipe cleanup and reaping occur
  on the serial queue. A new app launch is required to reset the latch.

## Limits

The trusted base includes the Mac account, build tools, reviewed checkout
and existing Python installation. Local ad hoc signing gives no publisher
identity. The runtime hash detects changes since build time. It does not
certify the entire Python installation. The interpreter launcher and
Python.app host passed separate strict PSF signing checks. A broader
strict resource check of the installed framework reported 5,662 added
files, including bytecode and documentation. No system files were repaired,
removed or re-signed. Standard-library integrity beyond these checks
remains a trust assumption.

The IPC deadline starts after preflight validation. macOS file-access
decisions may delay preflight. Do not grant additional access to work around
a failed check. A suspended child cannot handle EOF until it runs again.
The test for loss of the parent used a responsive child. Sleep and wake
behavior and simultaneous suspension of both processes remain unverified.
There are no live action approvals in this build. Session invalidation is
tested at the protocol boundary. Executor and approval integration require
separate review.
