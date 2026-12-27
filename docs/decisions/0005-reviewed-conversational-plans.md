# ADR 0005 — Review bounded plans before executing them

**Architecture v0.3 · Stage 10**

## Context

A language model can insert plausible actions, choose the wrong resource or
misread negation. Even schema-constrained model output needs independent
checks. Keep Stage 9 working without a language model and isolate AI_RD from
the conversational layer.

## Decision

- Accept a short text request. Reject out-of-scope syntax and prohibited
  actions before inference. Ask for missing targets in a separate turn.
  Keep only current session context. Do not send history, files, credentials,
  audit logs or grants to the model.
- Use a text-only planner interface. The optional Mac provider calls
  Apple's [SystemLanguageModel](https://developer.apple.com/documentation/foundationmodels/systemlanguagemodel)
  with a constrained generation schema in a separate Swift process. The
  application launches a fixed script and supplies input over stdin.
  The evaluation-only completion adapter also accepts recorded replies.
  There is no hosted client or fallback to a paid endpoint.
- Restrict output to four operation identifiers. Python constructs all
  targets, tools and dependencies. The executor accepts no generated
  paths, scripts, URLs or permission instructions. Compare proposals to an
  independent offline reading. For unfamiliar phrasing the model may
  identify analysis of a named sample. Editor actions require an explicit
  deterministic match. Unresolved requests require clarification or refusal.
- Show the canonical plan before execution. A confirmation is session-local,
  expires in five minutes and is checked against the journaled plan. Bind
  the preview to the observed permission generations. Check all required
  grants before the first effect and again during each step. Delegate editor
  effects to the existing Stage 9 preflight, launch and verification logic.
- Give read-only research its own grant and pin both allowed sample digests.
  Verify regular files and reject links. Inspect the checked bytes through
  a temporary snapshot using the original AI_RD CSV inspector. No independent
  test or validation datasets are exposed through this tool.
- Run steps sequentially with an explicit dependency on the preceding
  verified step. Use the Stage 9 exclusive task lock and persistent journal.
  Stop on revocation, cancellation, timeout, failure or unknown status.
  A retry creates a fresh preview of eligible unfinished work only.

## Consequences

The same user account remains the local trust boundary. Signed-in processes
can use the local CLI. The journal records canonical plans, transitions and
redacted outcomes. It does not store raw requests, full replies or research
measurements. Only in-session work can be confirmed or retried. No pending
task is replayed on restart. A crash can leave an unknown effect requiring
manual inspection. Cancellation cannot close a workspace that already opened.

The narrow vocabulary is deliberate. Support for unconstrained tool creation,
parallel workflows, voice, personal memory and remote devices is outside this
decision. Future providers must pass their own privacy and evaluation gates.
