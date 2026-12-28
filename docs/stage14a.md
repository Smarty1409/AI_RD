# Stage 14A — Native FRIDAY application, local worker and text conversation

## Launch on this Mac

1. In Finder, open **Desktop → AI_RD → build**. Double-click **FRIDAY.app**.
   Alternatively, press Shift-Command-G and enter `~/Desktop/AI_RD/build/`.
2. Look for **FRIDAY** in the menu bar and the status window. Closing the
   window leaves FRIDAY in the menu bar. Choose **Show FRIDAY** to reopen.
3. Read the application and worker states separately. **Application · Ready**
   means the Swift shell is running. **Python worker · Ready** requires
   both the v1 handshake and the first successful ping. Closing the window
   leaves the same worker running until Quit or Emergency Stop.

No Terminal window or microphone permission is needed. Keep this local
development bundle in `build/FRIDAY.app`. Its signed resources pin the
checkout and existing virtual environment. Moving it or changing a pinned
module requires a reviewed rebuild. It has an ad hoc signature and has
not been notarized or packaged for distribution.

## Physical acceptance checklist

- Confirm the window fits its labels and both buttons are accessible.
- Check that **macOS permission** shows the status returned for this app.
  **FRIDAY input** must stay **Disabled** and **Recording** must stay
  **Not recording**, even if authorization is already allowed. Opening
  the app must not request microphone access.
- Close the window. Use **FRIDAY → Show FRIDAY** and check the same window
  reopens. Opening the bundle again should reuse the running instance.
- Choose **Emergency Stop** in the window or menu. Look for **FRIDAY ·
  Stopped** in the menu bar and **Emergency stop active** in the window.
  Reopening the window must leave the stop in effect.
- Choose **Quit FRIDAY**. Confirm the menu item disappears. Double-click
  the bundle to begin a fresh session. Try the other stop control and quit.

Emergency Stop latches locally, clears the visible conversation, blocks
reconnection and stops the owned worker even if it cannot answer. The shell
has no audio engine, live approvals or action dispatch. It cannot stop
separate CLI sessions.

## Build and test from the repository root

The build uses the installed Apple Command Line Tools and the Swift
package under `macos/`. No external Swift dependencies are declared.
The package targets macOS 14 or later. Only the current M2 Mac running
macOS 27.2.1 with Swift 6.4.2 has been tested.

Quit any running copy before rebuilding. The script stages a fresh icon,
Info.plist and release binary, signs the bundle locally and verifies the
signature before replacing a previous verified local build. It does not
install the app, change security settings or register a login item.

```sh
./scripts/build_macos.sh
./scripts/test_macos.sh
.venv/bin/python -I -S -B scripts/test_worker_app.py
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -W error -m pytest -q -p no:cacheprovider
```

The generated app and SwiftPM scratch files are under the ignored
`build/` directory. Rebuild after checking out the source on a fresh Mac.
SwiftPM on this Command Line Tools installation emits nonfatal linker
warnings for two missing Xcode-style search directories under
`CommandLineTools/Developer`. The test script explicitly supplies the
installed Swift Testing macro and runtime paths. Swift compiler warnings
are treated as errors.

The native test command builds its own signed bundle in `build/verification`.
The subsequent application test launches that bundle six times and exercises
crashes, pauses and quits on its own processes. Expect temporary FRIDAY
windows. It leaves the regular Finder build in place.

## Isolated Python compatibility test

The test script verifies the current Python Software Foundation interpreter
path and signing requirement before starting the checkout's virtual
environment with a minimal environment from `/`. It runs an import-only
test with `-I -S -B`. The import-only diagnostic is separate from the
production worker tests. Neither opens personal storage.

Ordinary `-I` found the editable packages through site initialization.
Adding `-S` removed that discovery. The stricter test checks the exact
initial module path, virtual environment, source ownership and file modes.
It accepts just the known single-line editable marker and appends the
validated checkout source directory. It does not execute any .pth code.
It checks the imported file origins of `friday.workflow`, `friday.journal`
and `ai_rd.analysis`. This check is deliberately specific to the existing
PSF Python 3.14 interpreter and AI_RD 0.2.0 editable install. A changed
installation needs review. This is a developer diagnostic, not a
production worker bootstrap.

## Verification on 27 December 2026

- The ARM64 release build, plist validation and strict local signature
  verification passed. LaunchServices opened the bundle twice and reported
  one fully launched accessory instance at the expected path.
- A separate launch from outside the checkout had no child processes.
  SIGTERM followed the normal AppKit termination path and exited with code 0.
- Six Swift tests passed for authorization mapping, disconnected startup,
  synchronous stop, idempotent termination, menu wiring and window lifecycle.
  The native tests instantiate AppKit components in the test process.
- All 661 existing Python tests passed in 16.22 seconds. The isolated
  Python 3.14.10 import check passed. A negative test without `-S` was rejected.
- The user subsequently confirmed successful launch and a working native
  interface in the Stage 14A.1 physical review.

The [native shell decision](decisions/0009-native-macos-application.md)
records the scope and the conditions for later integration.

## Stage 14A.2 — Secure Swift–Python IPC

The [protocol decision](decisions/0010-private-swift-python-ipc.md)
defines v1 framing, session establishment, request correlation, limits
and the full message set. The Stage 14A.2 shell remained disconnected.
Stage 14A.3 introduced the production worker.

The test harness pins the interpreter and reuses the isolated startup
checks, including checking the origin of `friday.ipc`. The test-only
child inherits anonymous pipes. It echoes clarification text, answers
pings and denies permission requests. It never loads the planner, calls
an executor, changes permissions, opens memory or accesses audio.
The parent runs real cross-language exchanges and separate malformed
input tests. The ordinary import check still runs after the Swift suite.

### Verification on 28 December 2026

- All 757 Python tests passed in 14.02 seconds with warnings as errors.
  This includes the previous 661 tests and 96 IPC cases.
- All 25 Swift tests passed on three consecutive runs in 0.550, 0.540
  and 0.553 seconds. Six original shell tests, 15 Swift protocol and
  transport tests, and four cross-language tests ran each time.
- The cross-language checks covered the ready handshake, request IDs,
  Unicode round trips, denial, shutdown, malformed frames, repeated
  requests and replay in both directions across fresh sessions. Voice
  fields used synthetic metadata only.
- Boundary tests accepted a fragmented 65,536-byte payload and rejected
  an excessive prefix before reading a body. Stalled reads and writes,
  closed pipes, invalid state transitions and canceled tasks were tested.
- Python 3.14.10 passed isolated startup with `-I -S -B`. The ARM64 Swift
  release product built with compiler warnings treated as errors. The
  known Command Line Tools linker warnings remain. The original reviewed
  bundle passed strict signature verification and was left in place.

## Stage 14A.3 — Worker lifecycle

The [lifecycle decision](decisions/0011-native-worker-lifecycle.md)
describes the launch checks, local trust assumptions and recovery limits.
The menu and window show worker state independently of application state.
**Validation failed** means the app refused to start or accept the worker.
Check the app location, reviewed sources, environment and local signatures.
**Restart limit reached** means automatic recovery has stopped. Review
the failure before restarting. The app never replays a request.

### Verification on 28 December 2026

- 769 Python tests passed in 14.80 seconds, including the previous 757.
  The new cases cover startup identity, source ownership, isolated loading,
  malformed handshakes and denial without invoking a workflow, SQLite or
  external tools.
- 34 Swift tests passed on three consecutive runs in 2.097, 2.163 and
  2.100 seconds. All 25 previous tests remain. The nonblocking pipe test
  now polls for EOF before checking for zero dispatched bytes.
- The production child handled 12 correlated pings in one session and
  rejected conversation and permission requests. Startup with an injected
  Python search path failed before ready. The native delegate reflected
  readiness and ignored late readiness after Stop. Emergency Stop returned
  within the 250 ms assertion while the child was suspended during a read.
- Six signed application launches covered two normal quits, three worker
  crashes with only two replacements, a stalled heartbeat and recovery,
  quitting during a stall and abrupt parent loss. The harness checked
  that every observed worker PID disappeared. The initial shutdown test
  exposed a nested AppKit run-loop deadlock. Scheduling the completion
  on that loop fixed it. Clean quits subsequently reported worker exit 0
  and application exit 0.
- The regular ARM64 executable and worker manifest matched the signed
  verification build byte for byte. The known Command Line Tools linker
  warnings remain. No microphone, voice, chat, approval UI or action
  integration was added.
- Launch Services started the final app and its child in 6.81 seconds
  on this run. Two reopen requests retained the same PID pair past the
  20-second idle watchdog. One RSS sample showed 92,064 KiB for FRIDAY
  and 28,768 KiB for Python. This snapshot cannot establish peak usage or the amount
  of unique memory. No sleep, battery or long-duration benchmark was run.

## Stage 14A.4 — Native text conversation

Wait for **Python worker · Ready**, enter one line of up to 400 Unicode
scalars, and press Return or **Send**. Example buttons fill the field for
review. They do not submit a request.

| First message | Follow-up | Expected response |
| --- | --- | --- |
| Hello, FRIDAY! | What can you do? | Greeting and offline help |
| Summarize the sine or pendulum sample | pendulum | Clarification, then a sample preview |
| Check AI_RD | Open it | Two related previews for the same workspace |
| Check AI_RD then open it | Run | Ordered preview, then an execution refusal |
| What is my preferred sample? | Inspect my preferred sample | Current authorized preference and preview, or a memory permission notice |
| What do you remember about morning? | Run my morning workflow | Matching saved information and a preview if the workflow exists and access is allowed |

Use **Cancel** or Escape while a message is pending. The old conversation
ends. **New chat** clears the transcript and starts a clean worker session.
Typing **cancel** while answering a clarification clears the current
question and previous preview. **Emergency Stop** blocks further requests
until the app is relaunched. Memory changes and execution remain under
the existing CLI controls. See the [native text decision](decisions/0012-native-text-preview.md)
for data retention, permissions, recovery and known limits.

### Verification on 28 December 2026

- All 789 Python tests passed in 15.15 seconds. The 20 new conversation
  cases include authorized retrieval, revocation, correction, deletion,
  expired and uncertain records, identity checks, session isolation,
  clarification and refusal of unsupported or sensitive requests.
- All 42 Swift tests passed on three consecutive runs in 2.914, 2.752
  and 2.671 seconds. The AppKit field test entered a greeting, submitted
  with Return and received a correlated reply in the window. The earlier
  worker test now requires a text preview for the previously unavailable
  workspace request and retains denial checks for permission changes
  and voice submissions.
- Suspending Python during a message verified that Cancel and Emergency
  Stop each returned within the 250 ms test bound. Mid-turn process loss
  reported interruption, cleared context and did not resubmit the message.
  All six application lifecycle trials passed, including checks for
  orphaned test workers.
- A separate live IPC check used a synthetic preference in the verification
  worker's temporary SQLite database. Read access enabled retrieval.
  Revocation prevented both a fresh lookup and repetition of the recalled
  preview. The journal showed one preview-only event and no executable
  plan, started step or verified action. The fixture was removed on exit.
- The signed Finder executable and manifest matched the verification build.
  Launch Services reported one app and worker after 3.15 seconds on this
  run. Two reopens retained the same pair. No personal memories were
  inspected during verification.
