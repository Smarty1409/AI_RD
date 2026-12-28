# ADR 0009 — Native macOS application shell

## Decision for Stage 14A.1

Build a local SwiftUI status window hosted by AppKit. An NSStatusItem
owns the visible menu. LSUIElement keeps FRIDAY available when its last
window closes. The same window and state are reused on reopen. Quit and
normal termination both release the window and menu.

A main-actor stop latch changes state before any synchronous local cleanup.
Callbacks registered after the latch fires run immediately. A stopped
session cannot return to Ready by reopening its window. Only a fresh
launch resets the latch. There is no Python dependency in this path.

Read microphone authorization at startup, on activation and on window
reopen. Authorization, input enablement and evidence of actual recording
have separate meanings. This shell has no capture capability and cannot
display an active recording state. It requests no microphone access.

## Boundaries for subsequent review

The app has no worker, communication channel, action dispatch, approvals
or speech. The isolated import check is separate from the app. Existing
CLI grants and memory remain untouched. Future integration must keep
local audio shutdown, approval invalidation and dispatch blocking independent
of Python. A stalled worker must never block the native stop control.

Any future spoken success must come from independently verified executor
evidence for the current operation. An interpretation, proposed plan,
approval, started action or predicted outcome cannot supply that evidence.
No part of the shell can issue a spoken success message.

Local ad hoc signing makes this a development build. Consistent microphone
permission attribution across rebuilds is unverified. The full Stage 14A
acceptance gate and checkpoint remain pending.
