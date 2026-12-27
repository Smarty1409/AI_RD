# ADR 0008 — Reviewed YouTube playback in a dedicated browser

## Decision

Use the existing authenticated workflow and one scoped YouTube permission.
A deterministic parser can propose only a standalone latest-video action.
Keep browser targets out of the model vocabulary, persistent personal
memory and automatic retry. Require terminal review for each action.
Prefer [YouTube handles](https://support.google.com/youtube/answer/11585688)
over approximate name matching. Pin the official ID for the registered
Techno Gamerz example. Other handles can change ownership over time.

Discover standard Mac application directories. Verify Chrome's signed
bundle, nested code, Google team and bundle identifier with macOS
`codesign`. Strict metadata validation flagged Finder information on
this Mac, so the adapter uses deep signature verification without the
extra strict metadata rule. The installed app was left intact.

Launch a disposable browser profile over inherited pipes. This follows
[Chrome's separate-profile guidance](https://developer.chrome.com/blog/remote-debugging-port).
No external control port, saved user profile, extension, paid API, driver
download or Python dependency is needed. Disable downloads and extensions.
Build the three top-level destinations locally. Check main document
requests and the origin of DOM observations. Extract bounded fields and
rebuild watch URLs from validated IDs. Keep the browser under supervision
until the session ends. Close only FRIDAY's browser and its temporary data.

## Trade-offs

The DOM varies with region and site updates. Identity, listing and
non-ad playback checks fail closed when required evidence is absent.
This adapter constrains FRIDAY's own navigation. It is not a network
firewall or a sandbox for arbitrary user activity, and page subresources
and frames can contact other services. A single approved viewing session
occupies the local executor. See the [measured results](../stage13.md).
