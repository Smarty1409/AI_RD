# Stage 14A — Native FRIDAY application, local worker and controlled actions

## Launch on this Mac

1. In Finder, open **Desktop → AI_RD → build**. Double-click **FRIDAY.app**.
   Alternatively, press Shift-Command-G and enter `~/Desktop/AI_RD/build/`.
2. Look for **FRIDAY** in the menu bar and the status window. Closing the
   window leaves FRIDAY in the menu bar. Choose **Show FRIDAY** to reopen.
3. Read the application and worker states separately. **Application · Ready**
   means the Swift shell is running. **Python worker · Ready** requires
   both the v1 handshake and the first successful ping. Closing the window
   leaves the same worker running until Quit or Emergency Stop.

No Terminal window is needed. Microphone permission is optional for typed
interaction. Keep this local
development bundle in `build/FRIDAY.app`. Its signed resources pin the
checkout and existing virtual environment. Moving it or changing a pinned
module requires a reviewed rebuild. It has an ad hoc signature and has
not been notarized or packaged for distribution.

## Physical acceptance checklist

- Confirm the window fits its labels and both buttons are accessible.
- Check that **macOS permission** shows the status returned for this app.
  Before **Talk**, **FRIDAY input** must stay **Disabled** and **Recording**
  must stay **Not recording**, even if authorization is already allowed.
  Opening the app must not request microphone access.
- Close the window. Use **FRIDAY → Show FRIDAY** and check the same window
  reopens. Opening the bundle again should reuse the running instance.
- Choose **Emergency Stop** in the window or menu. Look for **FRIDAY ·
  Stopped** in the menu bar and **Emergency stop active** in the window.
  Reopening the window must leave the stop in effect.
- Choose **Quit FRIDAY**. Confirm the menu item disappears. Double-click
  the bundle to begin a fresh session. Try the other stop control and quit.

Emergency Stop latches locally, clears the visible conversation, blocks
reconnection and stops the owned worker even if it cannot answer. Check
any action that was already dispatched. Stop cannot close launched apps
or cancel a separate CLI session. The native shell has no audio engine.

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

## Stage 14A.5 — Native approval and controlled launch

The [approval decision](decisions/0013-native-action-approval.md) covers
target validation, execution boundaries and recovery. Keep FRIDAY in
the build directory. Use the window labeled **Approval required**.

1. Wait for the Python worker to show **Ready**. In a fresh chat, type
   **Open Calculator** and press Return. Check the exact Apple bundle
   path and local risk classification. Calculator should not start yet.
2. Choose **Decline** or press Escape. Verify the refusal. Repeat the
   request and choose **Approve once** within 60 seconds to launch it.
   Check the live app and FRIDAY's verification message.
3. Try **Open TextEdit**, **FRIDAY, open WhatsApp.**, **Open my browser**,
   **Launch Spotify** or **Open VS Code**. Review each path, identifier and
   signing team. Approve each app separately. A running instance may
   come forward or restore windows. A verified process does not guarantee
   a usable window. Ask for **Open MissingFRIDAYApp123456** and confirm
   that no approval appears. For duplicate copies use the exact selector
   in the question, for example **Open Editor ID 123456789abc**. The code
   selects one copy and grants no permission.
4. **Open AI_RD in VS Code** requires an existing valid Stage 9 workspace
   grant as well as the click. If it is missing, FRIDAY shows a preview
   and leaves the editor closed. The owner can review the existing
   `friday status` and `friday grant` controls in the CLI. This increment
   never grants access automatically.
5. **Open https://example.com** displays the URL and external risk.
   Approve only if you want the default browser to contact the site.
   A verified handoff does not confirm page loading.
6. To test expiry, leave a review open for over a minute. Request a new
   preview after expiration. If the worker disconnects or an action is
   interrupted, inspect the actual target before retrying.

The existing `friday status` command shows recent production audit entries.
The signed verification build uses an isolated journal, so its decisions
do not populate your production history.

### Stage 14A.5 software verification on 28 December 2026

- The full Python suite passed 845 tests in 13.68 seconds. The 56 new
  cases cover target validation, one-use approval, expiry on either clock,
  grant replacement and revocation, stale and tampered plans, cancellation
  via IPC, simulated launch and workspace evidence, timeouts and audit outcomes.
- The Swift suite passed 49 tests in 3.645 seconds. The seven additions
  check target substitution, website rules, one-use state, expiry, real
  proposal and decline exchanges, Emergency Stop and a worker crash during
  review. No automated test clicked Approve once on a real action.
- Both the signed verification app and its nested launch helper passed
  strict local signature verification. The standalone helper refused an
  unregistered operation and a caller outside the native process chain.
  The two existing Command Line Tools linker search-path warnings remain.
- **Physical acceptance pending.** The signed verification app was launched.
  Calculator was absent before the trial. macOS prompted about Desktop
  access for the rebuilt development app. The user reported declining the
  permission and could not perform the approval click. The worker was
  observed, but no approval, dispatch or Calculator launch was observed.
  The verification app and worker exited. There is no live success claim
  for Calculator, TextEdit, the VS Code workspace or a browser handoff.

For a later physical check, use the signed `build/verification/FRIDAY.app`
with its isolated test journal and the steps above. Check the window heading
**Approval required**. A previous running copy may still say **Preview only**.
If macOS blocks access, stop the test. Any permission change is the owner's
decision. Once ready to replace the old Finder build, quit it after saving
any needed conversation details, then run the regular build command above.

### Installed application revision

[ADR 0014](decisions/0014-installed-apps.md) supersedes the two-application
registration rule above. The new window reads **Installed apps · Approval
required**. Use the normal build for ongoing use. The verification copy in
`build/verification` has the same application and helper code but uses a
temporary journal that is removed on normal shutdown. Quit that copy before
opening the regular build.

The old parser and Swift target validator accepted only Calculator and
TextEdit. WhatsApp therefore could not produce an actionable preview. The
installed copy was present in `/Applications`, with a valid signature and
a direction mark in its display name. Matching handles this mark without
relaxing the filter on control characters in user input.

A read-only inventory on the development Mac found 111 bundles, 107 with
eligible metadata and 106 passing the static signing and identity checks.
These counts describe a snapshot. They are not counts of successful launches.

| Location | Bundles | Verified identities |
| --- | ---: | ---: |
| /Applications | 32 | 29 |
| /System/Applications | 65 | 64 |
| /System/Library/CoreServices/Applications | 12 | 12 |
| System application cryptex | 1 | 1 |
| ~/Applications | 1 | 0 |

The registry matched Calculator, TextEdit, Google Chrome, Safari, VS Code,
WhatsApp, Discord Canary and Spotify. “My browser” resolved to Chrome.
“Discord”, “Photoshop” and “MissingFRIDAYApp123456” had no match.
The signed-worker tests declined real previews and checked missing requests
without issuing a launch. Separate physical trials used the user's own
**Approve once** clicks.

#### Launch revision test results, 28 December 2026

- The Python regression run passed 874 tests with warnings treated as errors.
  The native run passed 57 Swift tests in eight suites, including real
  signed-worker previews, malformed identities, selection drift, unsafe
  filesystem entries and pipe framing. Isolated Python imports passed.
- All six worker lifecycle launches passed, including restart exhaustion,
  suspended workers, normal shutdown and parent loss. The regular and
  verification builds passed strict signature checks and their application
  and launch helper executables compared byte-for-byte.
- WhatsApp verified the previously running signed copy. Discord Canary
  relaunched a different build under its updater directory with a different
  code hash. The result stayed unknown. FRIDAY never selected Canary for a
  plain Discord request.
- Initial Chess and Mail trials were also unverified. On this M2 an Apple
  universal bundle can report a default arm64e.x1 static hash while running
  its arm64e slice. A live Apple process reproduced that mismatch. Requiring
  strict validation of every architecture and comparing against the signed
  hash set verified that same process. No path or signer checks were removed.
- The corrected regular build recorded an approved, successful Spotify
  launch. Spotify was absent beforehand and the new process matched its
  expected bundle, ID and signed code. Verification does not establish
  playback or readiness.
- The operator reported that Calculator, TextEdit, Safari, VS Code, WhatsApp
  and Spotify opened and the missing test name did not. This is human
  feedback. Independent action evidence was collected for WhatsApp and
  Spotify, not all six trials.

## Stage 14A.6 — Native push-to-talk

Open **build/FRIDAY.app** and look for **Local voice · Approval required**.
Wait for the worker to show **Ready**. Leave the message field blank.

1. If prompted by the **Allow mic…** button, decide whether to allow
   macOS microphone access. This does not start a recording. For a prior
   denial, review the FRIDAY entry under **System Settings → Privacy &
   Security → Microphone** yourself. Typing works without this permission.
2. Click **Talk · 7s** once. Wait for **Listening** and say “Open
   Calculator” or “Friday, open WhatsApp.” Press **Finish** or let the
   seven seconds elapse. Audio is local and capture ends before analysis.
   Use **Cancel** or Escape to discard a take.
3. Read the recognized command and verify the resolved identity. Decline
   mismatches. Only **Approve once** can authorize this launch.
   An uncertain result asks for another take. If US English recognition
   is unavailable on this Mac, use text.
4. Test cancellation and Emergency Stop separately. Stop must clear
   any approval and leave the microphone off. Quit and reopen to reset.

[ADR 0015](decisions/0015-native-push-to-talk.md) describes the session
permission, sample checks and timeouts. A signed build update can cause
macOS to request a new permission decision.

### Native voice software verification on 28 December 2026

- 885 Python tests passed with warnings treated as errors. 64 Swift tests
  passed in nine suites, including simulated input, no-sample timeout,
  cancellation, worker/OS revocation, low confidence and a signed-worker
  voice request that ended in a declined proposal.
- A test-only synchronous application signature scan delayed a simulated
  recording callback in the first concurrent run. Moving the scan off the
  main actor fixed the timeout. Both release builds and the standalone
  Stage 12 speech helper were compiled with the existing command line tools.
- All six worker lifecycle trials and isolated Python startup passed. The
  signed microphone build has the audio-input entitlement. The test suite
  never asked macOS for microphone access.
- On generated Samantha speech, the shared local recognizer returned the
  requested words for Calculator, WhatsApp, Safari, VS Code, Spotify and
  TextEdit. Five takes cleared the confidence gate. “Open text edit”
  averaged 0.683 and required a retry. A separate SwiftPM-mode recognition
  check returned “Friday, open calculator.” No target apps were launched
  by these audio tests. Synthetic speech cannot measure human accuracy.
