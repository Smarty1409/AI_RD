# ADR 0014 — Discover installed macOS applications at review time

**Stage 14A.5 revision.** This replaces the Calculator and TextEdit registration
rule in [ADR 0013](0013-native-action-approval.md). Its workspace, URL,
cancellation, one-use approval and audit policies continue to apply.

## Request and lookup

A standalone text request uses `open`, `launch` or `start` and a bounded name.
A greeting such as “FRIDAY,” is optional. Planning and memory cannot supply a
launch target. A future input adapter can submit the same explicit instruction
for review. There is no microphone, speech approval or shell command path.

The worker invokes the digest-pinned Swift helper in read-only lookup mode.
Every lookup rebuilds a local snapshot. The roots are `/Applications`,
`~/Applications`, `/System/Applications`, the CoreServices Applications
directory and the OS application cryptex used by Safari. Discovery descends
up to four subdirectories and visits at most 12,000 entries. It skips hidden
items, symlinks, package interiors and unsafe ownership or write permissions.
There is no scan of documents, Downloads, arbitrary volumes or the entire home
directory. The user cannot pass a path or launch options.

The registry reads bounded APPL metadata and checks the executable. Matching
uses signed name and display name fields, corroborated bundle names and
aliases. The VS Code alias requires a verified Microsoft identity. Case,
width, spaces, dots, underscores and hyphens normalize for comparison.
For “my browser” the system HTTPS handler must resolve to a verified candidate.
No network request is made. Names are matched exactly after normalization.
There is no edit-distance guess or automatic fallback to another edition.
Duplicate matches require a unique current identity prefix. A missing or
untrusted candidate cannot produce a launch approval.

## Binding and dispatch

1. A strict Security framework signature check requires an Apple trust chain,
   signed identifier matching the metadata and valid code across architectures.
   The helper binds the set of supported signed code directory hashes because
   the default static slice can differ from the running slice on Apple silicon.
   Each slice must agree on the identifier and signing team. The
   fingerprint binds canonical path, bundle ID, team where available, code
   hashes, build version, filesystem device and inode. The audit stores the
   request name, action risk and digests. No app path or approval ID is saved.
2. The IPC v1 app step requires exactly `operation`, `target` and `identity`.
   Both peers reject an absent or malformed digest. The Swift supervisor
   checks the original text, repeats discovery and compares the fingerprint
   before creating the native card. A mixed build fails closed.
3. After a single approval the worker checks the actor, journal, grants,
   cancellation and deadlines. The signed helper validates its parent chain,
   repeats lookup and rejects a different copy already running under that
   identifier. It returns its independently computed fingerprint over a
   private pipe. Only a matching result permits the worker to log dispatch
   and send the final byte. EOF, expiry or a mismatch prevents dispatch.
4. AppKit receives only the verified bundle URL. The helper checks the
   Launch Services result against the running PID, identifier, canonical
   path, finished-launch flag and live signing identity. An already running
   instance can be reactivated. FRIDAY reports a verified running process.
   This cannot certify foreground focus, a ready window or application content.
   An interrupted attempt is never automatically replayed.

## Limits

A signature establishes code identity, not publisher intent or app safety.
Review the publisher and location. Apps may restore state, use a network or
start services under their own existing permissions. Local ad hoc builds,
unverifiable signatures, unsupported layouts, names caught by credential or
command filters, and apps exceeding the verification deadline can be refused.
The scanner checks file modes and owner, not all ACLs. The final stat check
reduces substitution risk but Launch Services takes a path, so a hostile
same-account filesystem writer cannot be fully excluded. The local checkout,
operating system and signed development build are trusted. After dispatch,
cancellation cannot retract an OS launch. A fresh request and click are
required to try again.
