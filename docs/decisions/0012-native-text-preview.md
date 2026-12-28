# ADR 0012 — Native text conversation with preview-only planning

## Decision

Keep the existing [worker lifecycle](0011-native-worker-lifecycle.md)
and [IPC v1](0010-private-swift-python-ipc.md). The new native service
accepts `conversation.submit` with source `text`. It returns a reply,
clarification or closed-set error. A proposal is plain display text.
The app has no approval command, action endpoint or executor instance.
Voice submissions and attempts to change permissions remain denied.

Swift assigns each turn a UUID and passes it through the existing request
ID reservation and validation logic. The shell permits one outstanding
turn and keeps the last 60 transcript entries in memory. A reply must
match both the active worker generation and the pending turn. The
supervisor binds queued work to a specific child and performs all pipe
I/O off the main thread. Heartbeats share that serial queue.

The Python session uses the existing offline Stage 10 workflow through
`prepare(preview_only=True)`. The workflow receives only a journal.
No pending executable plan or approval ID is created. Short conversational
phrases and references to the last preview stay in the worker. The
existing planner resolves ambiguous steps and interprets follow-ups.
No remote provider, shell or NN-001 training path is involved.

## Privacy and memory

The production service authenticates the console owner on every turn.
Planning and memory lookups lazily open the CLI's private journal. The
Stage 11 reader checks the current workspace, access generation, record
revision, confirmation state and expiration. Remembered plans are
revalidated before repetition. Searches return at most three matches.
A memory hit cannot grant execution permission. There is no memory writer
in the native service. The separate verification bundle uses temporary
journals beneath the ignored verification directory. The storage location
cannot be supplied through a conversation or IPC message.

The native conversation does not save a transcript. Stage 10 still
records canonical planning events in SQLite, including the proposed steps
and registered targets. New chat does not erase the audit trail or saved
preferences. Revocation prevents future retrieval. It cannot retract
text already displayed. Clear visible history with New chat. Both the app
and worker reject likely credential patterns. Avoid entering secrets since
pattern matching cannot identify every sensitive string.

## Interruptions and limits

IPC v1 reserves task cancellation for approved work. To interrupt an
in-flight conversation, Swift invalidates its turn and generation
immediately, stops the old process and waits for reaping off the UI
thread before starting a fresh session. Cancel keeps previous text visible
with a session notice. New chat clears it. A disconnected worker cannot
finish the old turn or replay it after recovery. Emergency Stop latches
locally and prevents reconnection. An interrupted planning audit may
remain as an unknown outcome under the existing journal recovery rules.

This interface uses a bounded command vocabulary, a current clarification
and a recent plan. It does not provide general question answering.
Previewing a sample, workspace operation or media request never reads the
sample, opens an application or contacts a media service.
