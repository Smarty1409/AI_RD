# FRIDAY Stage 13 — Browser automation and media control

FRIDAY supports one online action on this Mac. It can search YouTube for a
reviewed channel, pick an eligible upload and verify that the video is playing.
Chrome is required for execution. Discovery, planning and ordinary offline
features work without YouTube access or a signed-in browser account.

## Try it

From the editable AI_RD checkout, check the installed browsers and preview
the local plan. Neither command opens a browser.

```sh
.venv/bin/friday browsers
.venv/bin/friday plan "Find Techno Gamerz's latest YouTube video and play it." --json
```

The reviewed destination should be `@technogamerzofficial`. The similar
`@TechnoGamerz` handle was a **different channel** in live search.
If you want playback from the official channel, grant it before starting
the conversation.

```sh
.venv/bin/friday grant --youtube @TechnoGamerzOfficial
.venv/bin/friday chat --planner offline
```

1. Type **Find Techno Gamerz's latest YouTube video and play it.**
2. Check the exact handle and action. Type **run** at the next prompt.
   A spoken command, a piped answer, `yes` or a saved preference cannot
   approve playback. A preview expires after five minutes.
3. Wait for FRIDAY to display the verified video ID, elapsed player time
   and frame counts. Keep the terminal open. Press Enter there to finish,
   or Ctrl-C to cancel. Either closes the dedicated browser.
4. Use **quit** at the conversation prompt.

You can ask for a different channel with **Play the latest YouTube video
from @ExactHandle**. Register the matching public handle first. This
replaces the one active YouTube grant. The supported subset is 3–30 ASCII
letters, digits, periods, underscores or hyphens after the @, starting and
ending with a letter or digit. A handle must be verified by the operator.
The Techno Gamerz display name is the only built-in alias. For other names
FRIDAY asks for the exact handle. Submit a new request with that handle.

```sh
.venv/bin/friday status
.venv/bin/friday revoke --youtube
```

The grant persists across restarts until revoked or replaced. Revoke from
another terminal to stop the session and disable later playback. To stop
only the current task, run `friday cancel TASK_ID` with the displayed ID.
Use a fresh preview after any permission change or failure. Global
`friday revoke` removes all local grants.

## Selection and verification

- The offline planner accepts a standalone latest-video request. No language
  model, memory entry or arbitrary URL can choose a browser operation.
  The same command is available through the voice preview path. Review
  the handle on screen even if speech sounded clear.
- The executor checks the signed-in owner, registered checkout, exact
  channel and grant generation throughout the session. The channel search
  and navigation are online even with `--planner offline`.
- An isolated Chrome profile searches the public channel results. FRIDAY
  requires one exact handle match, checks the channel header and, for
  [Techno Gamerz](https://www.youtube.com/channel/UCX8pnu3DYUnx8qy8V_c6oHg),
  checks the display name and pinned channel ID.
- Latest means the first eligible item among up to 30 rendered cards
  on the channel's default Videos tab with the Latest label. The English
  page needs a watch link, title, duration and relative posting age.
  Short links, members-only labels, scheduled, live, streamed and unavailable
  items are excluded. A page change, consent form, sign-in requirement,
  missing evidence or ambiguous identity can stop the task. FRIDAY does
  not silently move to another video after playback fails.
- Before reporting playback, FRIDAY checks the owner, watch URL, video
  identity, player visibility and readiness. Two non-ad samples must show
  at least 0.75 seconds of progress and more video frames after subtracting
  dropped frames. This establishes playback progress. It does not measure
  speaker volume, guarantee uninterrupted viewing or prove that someone
  watched the whole video.
- The startup deadline defaults to 60 seconds. Other task phases retain
  20 seconds. An explicit `--timeout` overrides both, up to 120 seconds.
  The listing polls individually allow ten seconds. Verified playback
  is supervised for at most two hours. The local executor remains busy
  during viewing. Losing the selected watch context stops the task.

The search handle is sent to YouTube. Chrome loads normal website resources
including third-party services and potentially ads. Do not sign in or use
the isolated window for other work. FRIDAY retains the handle, canonical
plan, playback evidence including video ID, and outcome in the local audit.
It skips personal task history for online playback. See the
[browser decision](decisions/0008-controlled-youtube.md) for boundaries.

## Measured verification · 27 December 2026

On the M2 Mac, discovery found Google Chrome and Safari. Only the signed
Chrome adapter runs. An early test stopped on YouTube's own theme refresh.
The adapter now permits the exact same URL with the single additional
`themeRefresh=1` field. Other destinations remain blocked.

Two real keyboard-confirmed runs selected the same
[public upload](https://www.youtube.com/watch?v=GhnCQ9EsYSE), shown at the
top of the Videos tab during the test. Both took about 36 seconds from
confirmation to verified playback using a 45-second startup deadline.
This measurement informed the default 60-second startup budget.

| Run | Player seconds | Video frames | Outcome |
| --- | --- | --- | --- |
| 1 | 0.10 → 0.88 | 11 → 52 | A separate CLI revoked access while playing. Session stopped and was audited as revoked. |
| 2 | 0.00 → 0.87 | 4 → 46 | Enter closed the session. The journal recorded success. |

A third startup was canceled by task ID. Piped confirmation was denied.
No controlled Chrome process or temporary profile remained after the tests.
All FRIDAY grants were off. No microphone was used for browser testing.

```sh
.venv/bin/python -W error -m pytest -q
.venv/bin/python -W error scripts/verify_stage7.py
.venv/bin/python scripts/evaluate_stage10.py
```

The complete suite passed 661 tests, including 83 offline browser tests.
The Stage 10 corpus matched 24 actions, four clarifications and eight
denials. Independent Stage 7 verification covered 720 datasets, 3,384
fits and 4,320 policy outcomes. Real browsing was tested separately on
one public channel. Layout changes, localization, availability, ads and
network speed can affect the result. General web browsing, alternate
browser control, account actions, background playback and Discord voice
automation are outside this stage.
