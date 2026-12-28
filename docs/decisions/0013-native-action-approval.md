# ADR 0013 — Native action approval

## Scope

Only an exact, standalone text request can produce an actionable preview.
The native worker parses it independently of model and memory output. The
Swift client matches the proposed operation and target back to the submitted
text. Both sides require a single action, validate targets, and reject
unexpected fields. Ordinary conversation, inferred references, sample
inspection, media plans and multi-step workflows retain preview-only behavior.
The CLI continues to use its existing commands and grants.

| Request | Risk | Required authority | Success evidence |
| --- | --- | --- | --- |
| Open Calculator or TextEdit | Low, local | Console owner and one explicit click | Apple signature and exact registered bundle, matching live PID and finished launch |
| Open AI_RD in VS Code | Medium, workspace | Same click and current Stage 9 checkout grant | Existing isolated editor profile and live window and folder checks |
| Open an HTTPS URL | External, network | One explicit click on the visible address | Launch Services accepted the URL and the expected default browser is running |

Calculator and TextEdit have fixed names, paths and bundle identifiers.
There is no free-form application lookup, shell, file picker or registration
editor. Websites must be explicit HTTPS URLs of at most 200 ASCII bytes
with a lowercase dotted DNS name and optional simple path. Omit credentials,
ports, IP literals, query strings, fragments, encoded characters, relative
segments, Punycode and local-name suffixes. The browser controls network
access, redirects, cookies and page rendering. URL syntax does not establish
the safety of a site, its actual IP address or its content. A browser
handoff cannot verify a loaded page.

## Decision lifecycle

1. Python authenticates the signed-in console owner, validates the checkout
   and current grants, and records the proposed operation, risk and a digest
   binding the exact target. Website paths and approval capabilities are
   omitted from the audit details.
2. The existing private IPC v1 connection carries a strict plan preview.
   There are two new step types, `app.open` and `web.open`. No arbitrary
   parameters or tools are accepted. The UI derives the risk and description
   from its own target type and displays **Approve once** and **Decline**.
3. A decision consumes the preview. Approval carries only the plan and
   approval identifiers. Both sides enforce a 60-second action lifetime
   in addition to the existing envelope, request, direction and replay
   checks. Rejection is followed by a ping to synchronize the stream.
4. Under the Stage 9 journal lock the worker checks the recorded preview,
   identity, permission revision, workspace grant generation, cancellation
   and deadline. The workspace path and application targets are fixed.
   Grants, revocations and superseding requests invalidate stale decisions.
5. The local helper is signed inside the app and checked against its startup
   digest. It verifies its PSF Python parent and enclosing FRIDAY app,
   accepts only pipe input, and uses AppKit Launch Services. VS Code still
   goes through the Stage 9 executor after caller attestation. The helper
   never launches a workspace, interprets a command line or runs a shell.
6. The worker emits correlated progress while waiting for evidence.
   **Cancel** requests cooperative interruption. The action deadline is
   20 seconds with a separate supervisor limit and existing frame timeouts.
   An attempt without evidence has an unknown outcome. A lost worker session
   clears outstanding decisions and never retries the action. Emergency Stop
   still latches in Swift independently of Python.

## Limitations

The local account, checkout and build environment remain trusted as in
[ADR 0011](0011-native-worker-lifecycle.md). Local ad hoc signing may cause
macOS to ask again about Desktop access after a rebuild. No security
settings are changed by the build or the worker.

Launching an app can restore windows or existing state. Cancellation cannot
roll back a request already accepted by macOS. A force-killed worker may
leave an unfinished journal marker. Stage 9 reconciles an interrupted active
task as unknown the next time it takes the exclusive lock. An abandoned
preview without a live worker has no reusable approval. Check the target
before issuing another request.
