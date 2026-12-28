# ADR 0010 — Private Swift–Python protocol v1

## Stage 14A.2 decision

Use two anonymous, unidirectional pipes for one local Swift parent and
one Python child. This avoids a listener, discoverable socket path, shared
files and external dependencies. `IPCClient.attach(to:)` configures a
Foundation Process before launch. Only the test harness starts a child.
The reviewed application remains disconnected.

Python reads commands on inherited stdin and writes events on inherited
stdout. Diagnostics stay off the wire. Both endpoints check for pipes and
disable further descriptor inheritance. Swift closes its ends on failure.
The Python caller owns its descriptors and must exit or close both after
any failure or shutdown. The test peer exits. Both endpoints permanently
invalidate a failed session. Never reopen a channel on the same descriptors.

The transport assumes a trusted parent, validated interpreter and trusted
checkout. Pipe access and fresh identifiers protect against accidental
cross-session traffic and replay. They provide no defense against a
compromised endpoint or someone with control of the process. No passwords,
tokens or session identifiers are supplied in launch arguments or the
environment. Protocol diagnostics omit message content.

## Frame and session rules

- Prefix each UTF-8 JSON object with an unsigned four-byte big-endian byte
  count. Accept 1 through 65,536 bytes. Check the prefix before reading
  the body. Handle partial and consecutive frames. Close on malformed
  bytes, duplicate keys (including escaped keys), unknown fields, truncation,
  invalid types, state errors and timeouts. There is no resynchronization.
- Each synchronous read or write has a five-second default deadline covering
  the entire frame. A single serial owner must do this work off the UI
  thread. Standby and supervision policy belong to the next increment.
- Every envelope has exactly `version` (integer 1), `session_id`,
  `request_id`, `sequence` (integer), `type` (string) and `payload`
  (object). Boolean and floating-point values cannot substitute for integers.
  Identifiers are 32 lowercase hexadecimal characters. Generate fresh
  identifiers using UUIDv4. No ID may be reassigned during a session.
- Swift sends `session.hello` with a fresh initial session ID, fresh request
  ID and empty payload. Python echoes those envelope IDs in `session.ready`
  and supplies a new `session_id` in its payload. All subsequent envelopes
  use that new ID. Replaying a hello cannot reinstate a previous session.
- Each direction starts at sequence 1 including the handshake and increments
  by exactly one. The 4,096-frame limit per direction bounds replay state.
  Reconnect with fresh pipes before exhaustion. A command always gets a
  fresh request ID. Events echo the pending command ID. One request can be
  outstanding, with one-way cancellation and shutdown available during it.

## Closed message set

| Swift command | Payload | Permitted Python response |
| --- | --- | --- |
| `session.hello` | Empty | `session.ready` as above |
| `session.ping` | Empty | `session.pong` with empty payload |
| `conversation.submit` | `source`, `text` and only for voice, `confidence` | `conversation.reply` or `conversation.clarify` with `text`, or `plan.preview` |
| `plan.approve` | Matching `plan_id`, `approval_id` | Task events bound to this approval request |
| `plan.reject` | Matching `plan_id` | One-way, discard preview |
| `task.cancel` | Active `task_id` | One-way, remaining events use the original approval request ID |
| `permission.status`, `permission.request`, `permission.revoke` | `scope` | `permission.changed` with matching `scope` and Boolean `allowed` |
| `session.shutdown` | Empty | One-way, terminal |

Text contains 1–400 Unicode scalars, no C0 or C1 controls or DEL, and
some non-whitespace content. Source is `text` or `voice`. Confidence is
a list of 1–128 finite numbers in [0, 1]. These are schema checks only.
Scopes are `workspace`, `research`, `microphone`, `memory.read` and
`memory.write`. A pending post-handshake request may terminate before
task start with `protocol.error` carrying only a `code` of `denied`,
`unavailable` or `invalid_state`. Invalid framing and protocol violations
close the connection without sending an error response.

A preview requires fresh `plan_id` and `approval_id`, Boolean
`approval_required` set to true and 1–4 distinct `steps`. Each step has
exactly an `operation` and a registered `target`. The initial pairs are
`vscode.preflight` or `vscode.open_folder` with `AI_RD`, and
`research.inspect` with `pendulum` or `sine`. No free-form paths,
executable names or shell arguments are accepted as steps. Approval
references are single-use, expire after five minutes on each endpoint
and are invalidated by rejection, a new submission or a permission
request or revocation. A reference grants no authority.

Each task event carries only `task_id`, equal to the approved plan ID.
`task.started` may occur once, followed by zero or more `task.progress`
events and a terminal `task.verified`, `task.unknown`, `task.failed` or
`task.canceled`. Failure and cancellation can occur before start.
Verification is rejected after cancellation. This ordering detects
inconsistent messages. It cannot prove a task ran. Future execution
still needs independent permission checks and executor verification.
No event, reply text or preview in this increment can trigger an action,
a spoken success message or a permission change.

## Verification boundary

The [native guide](../stage14a.md) lists commands and results. The
isolated test peer handles hello, ping, inert clarification echoes,
denial and shutdown. Unit fixtures check additional schemas and state
transitions. These checks establish wire compatibility only. Production
worker lifecycle, real approvals, executor evidence, emergency shutdown
of a frozen worker and audio integration remain separate acceptance gates.
