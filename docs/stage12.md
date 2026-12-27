# FRIDAY Stage 12 — Local English voice

**Recorded and live speech tested. Human command recognition remains unreliable.**
FRIDAY can propose the same workspace and sample tasks as [text conversations](stage10.md).
It speaks short questions, previews and verified outcomes. Use `friday chat`
for text-only use or memory edits. NN-001 has no speech or planning role.

## Try a recording first

Use the editable checkout on a Mac with macOS 26 or newer, compatible Swift
command line tools, the installed US English SpeechTranscriber asset and
an installed English voice. See the [voice decision](decisions/0007-local-voice.md)
for platform and privacy trade-offs. FRIDAY neither fetches speech assets
nor calls an external speech service.

This example creates a synthetic WAV in a fresh temporary directory.
It needs no microphone or action permission.

```sh
demo_dir=$(mktemp -d)
say -v Samantha -r 165 -o "$demo_dir/demo.wav" --data-format=LEI16@16000 \
  "Hey Friday, open my A I R D project in V S Code."
.venv/bin/friday voice --file "$demo_dir/demo.wav" --wake --planner offline
```

Check the displayed transcript and plan. Type `cancel` to discard the plan
or `quit` to exit. In a terminal, a typed correction replaces the request.
If asked which workspace to open, type `AI_RD`. Only a typed `run` after
review can execute. A pipe or redirected output limits file mode to a
preview. File mode reads one regular, non-symlink WAV, mono PCM16 at
16 kHz, up to 12 seconds and 512 KiB. The input file belongs to you.

## Hardware acceptance status · 27 December 2026

The M2 identified its built-in MacBook Pro Microphone at 48 kHz mono.
An initial request without a FRIDAY grant was denied. After the human
operator allowed microphone access, macOS authorization changed from
undetermined (0) to authorized (3). We used the actual CLI with the
offline planner, silent replies, ten-second takes, no action grants and
no typed execution approvals.

| Spoken prompt requested | Observed outcome |
| --- | --- |
| Open my A I R D project in V S Code | Heard “ARRD” and “VS Code”. Asked which workspace. |
| Hey Friday, check A I R D, then open it in VS Code | Heard “ARD” and “VS Code”. Refused. |
| Repeat the first request with background noise | Heard a different check/open phrase including “ARD” and “VS Code”. Refused. |
| Inspect the pendulum sample | Insufficient confidence. Asked for a repeat. |

Zero of four cued takes produced the requested plan. On the three project
takes the displayed text contained VS Code three times and AI_RD zero
times. The noise trial played six seconds of seeded white noise through
the system output during capture. The room level and signal-to-noise
ratio were unmeasured. A possible cue or timing mismatch in that take
precludes attributing the difference to noise alone. These are observed
outputs against the requested prompts, not independent word-level
ground truth. No raw human audio was retained, no uncertain project
alias was added and no action ran. Keep keyboard review mandatory.

We repeated four trials with 12-second windows after the operator requested
a retry. “Inspect the pendulum sample” came through followed by a second
phrase, which triggered duplicate-step rejection. “Visual Studio Code”
was correct but the project became “ARD”. Saying **“Open A I underscore
R D in V S Code”** produced the exact workspace plan in quiet conditions.
With six seconds of noise the output was “Open AI underscore RD in VS Code”,
which prompted clarification. We added an explicit normalization for
the spoken separator and verified that transcript in a regression test.
The new normalization was not retested with live sound. “ARD” and “ARRD”
still require clarification. Across the original and repeated trials
one of eight prompted takes reached the intended plan before this fix.
All six project trials contained the application name. No plan was executed.

For each of Ctrl-C, a 3.5-second task timeout and a separate
`friday revoke --microphone` during capture, CoreAudio's default input
`kAudioDevicePropertyDeviceIsRunningSomewhere` measured 1 while listening
and 0 on two post-stop checks about 0.6 seconds apart. FRIDAY reported
canceled, timed_out and revoked respectively. No partial command was
planned. These observations do not establish exact shutdown latency.

**OS revocation remains unverified.** The operator reported switching
off macOS microphone access. Fresh AVFoundation checks from the VS Code
host, including a separate status-only process built with the helper's
Info.plist, still returned authorized (3). Computer Use did not have access
to inspect System Settings. No further recording was attempted. The
FRIDAY grant was revoked and CoreAudio reported idle. Recheck the
responsible host after a user-controlled restart before assuming the
OS denial is effective. Full hardware acceptance remains open.

## Repeating the live microphone check

Run only when you want a live test. All four grants start independent.
Check existing grants first. The editor grant is needed only to carry
out the final workspace action.

```sh
.venv/bin/friday status
.venv/bin/friday grant
.venv/bin/friday grant --microphone
.venv/bin/friday voice --wake --seconds 7 --planner offline --timeout 45
```

1. Confirm that the microphone starts off. Press Enter at the empty prompt
   for one take. On first use, macOS may request microphone access.
   Denial must leave the microphone off and produce no plan. Review
   **System Settings → Privacy & Security → Microphone** if access is denied.
2. For an authorized take, wait for **Listening • microphone ON**. Say
   “Hey Friday, open my AI_RD project in VS Code.” The microphone should
   turn off after seven seconds. No further audio should be captured
   until a new keypress. A missing or uncertain wake phrase should prompt
   a repeat. The prefix is checked after transcription.
3. Confirm that the preview names the registered AI_RD checkout and VS Code.
   If it is correct, type `run`. Verify that the actual folder opens in
   the dedicated editor window and that the spoken success follows the
   printed verification. Check voice intelligibility and pacing.
4. For interruption checks, explicitly start another take and press Ctrl-C.
   For a separate revocation check, start a take and run
   `.venv/bin/friday revoke --microphone` in another terminal.
   Check that capture ends, the partial take produces no plan and the next
   keypress cannot record. Check revocation in macOS separately if needed.
5. Type `quit`. Use `friday revoke --microphone` to remove just the
   FRIDAY microphone grant. If all grants were initially off, use
   `friday revoke` to remove all test grants, then check `friday status`.
   A FRIDAY revocation does not change the macOS permission setting.

## Controls and safeguards

| Control | Effect |
| --- | --- |
| `--wake` | Require a leading “Hey Friday” in the same take as the command. No continuous monitoring. |
| `--seconds 2` through `--seconds 12` | Length of one keyboard-initiated take, default 7 seconds. |
| `--speaker Daniel --rate 155` | Select Samantha (default), Daniel, Karen or Moira if installed. Rates range from 110 to 240 words per minute, default 170. |
| `--silent` | Text replies only. Speech output failures also allow text review. |
| `--planner offline` | Use the deterministic Stage 10 planner. The default `auto` tries the local Apple planner with offline fallback. `apple` requests strict model use. |
| `--timeout 45` | Deadline per active phase, default 20 seconds, maximum 120. Allow time for the OS prompt, capture and recognition. The keyboard prompt is idle. |
| Ctrl-C or `friday cancel TASK_ID` | Interrupt an active phase. Interrupting the spoken preview discards it. Canceling after dispatch cannot undo an action. Check the recorded outcome. |

The parent checks the signed-in owner, cancellation, deadline and microphone
grant generation between short subprocess waits (50 ms target). A change
during helper compilation, recording or recognition invalidates the take.
The native capture loop checks OS authorization and parent presence.
These checks are best effort under load. Ctrl-C stops the current task.
Revocation also blocks subsequent recordings. The wake phrase and the
microphone grant convey no editor, research or memory authority.

Audio stays in memory during capture. FRIDAY displays accepted transcripts
in the terminal and keeps redacted phase events and canonical plans in
its private SQLite journal. Terminal scrollback may retain visible text.
Avoid speaking secrets. Keyword filtering cannot identify every credential.
[Authorized memory](stage11.md) can resolve preferences and workflows.
Write access can record verified task sequences. Speech cannot change grants,
write facts, confirm a plan or run shell commands.

## Measured results

Apple M2 with 16 GiB unified memory, macOS 27.2.1 and Python 3.14.10.
Run from the checkout with existing tools and installed voices.

```sh
.venv/bin/python -W error -m pytest -q
.venv/bin/python -W error scripts/verify_stage7.py
.venv/bin/python -W error scripts/evaluate_stage12.py
```

- **577 tests passed** including the previous 500 and 77 Stage 12 cases.
  The suite uses temporary grants, simulated audio input and real
  interruptible child processes. The Swift helper also compiled with
  warnings treated as errors. The independent Stage 7 verifier reproduced
  720 datasets, 3,384 fits and 4,320 policy outcomes.
- A synthetic “Hey Friday” WAV produced the intended proposal through
  both the offline and Apple planners. After terminal approval with a
  temporary grant, the offline path opened the actual checkout. The
  Stage 9 verifier confirmed the VS Code folder before the spoken response.
  All test grants were removed. Ctrl-C interrupted real `say` playback and
  discarded its pending preview. A 50 ms deadline returned exit code 124.
- “Open my project” prompted a workspace question. Low-confidence
  recognition of the sine request prompted a repeat. A missing prefix,
  a deletion request, spoken approval, silence and stationary noise
  produced no executable preview in the six control cases including
  the ambiguous request. High-confidence unauthorized requests are also
  covered by deterministic tests.

### Synthetic speech probe

Six prompts across three installed voices, each with clean audio and
three levels of seeded additive white noise. SNR is the nominal ratio
before integer rounding and clipping. The score requires the complete
ordered intent tuple. Held cases include signal rejection, missing wake
phrase, low confidence, clarification and planner refusal. No probe
executes a plan.

| Input | Correct plan | Held | Wrong plan |
| --- | ---: | ---: | ---: |
| Clean | 3 | 3 | 0 |
| 20 dB SNR | 2 | 4 | 0 |
| 10 dB SNR | 1 | 5 | 0 |
| 0 dB SNR | 0 | 6 | 0 |

Both clean synthetic workspace demos succeeded. Errors included “Okay”
for “Hey”, “IRD” for “AI_RD” and “signed” for “sine”. During development
the 20 dB and 10 dB results improved from 1 and 0 correct after accepting
“open AI_RD and VS Code” with both exact names. This is a development
probe on reused speech, with correlated noise variants. It cannot establish
real-speaker accuracy, false activation rates or robustness to room noise.

Signal checks use 20 ms windows. The 95th percentile power must exceed
0.00001 and eight times the 10th percentile, with fewer than 2% clipped
samples. Recognition must provide confidence scores with minimum 0.20
and mean at least 0.72. These are uncalibrated gates. Even an accepted
proposal can be wrong. Use a quiet room or type a correction.

### Resource observations

The probe denies network access to the measured recognition and synthesis
processes. macOS `time -l` reported the following figures. CPU is mean
user plus system time per call. RSS is maximum resident set size.

| Process | Calls | Median elapsed | Mean CPU | Maximum RSS |
| --- | ---: | ---: | ---: | ---: |
| Recognizer helper including rejected clips | 30 | 0.190 s | 0.011 s | 17.98 MiB |
| Synthesis to WAV | 10 | 1.240 s | 0.245 s | 25.39 MiB |

Shared system speech processes sampled during the probe reached a combined
79.27 MiB RSS. Positive changes in aggregate CPU time summed to 2.60 s.
Sampling can miss peaks and include unrelated system work. A separate
network-restricted offline CLI preview including compilation, recognition
and spoken output took 6.66 s elapsed and 1.57 CPU seconds with 188.66 MiB
maximum RSS. These are process measurements. Shared services operate
outside the process sandbox. The machine stayed connected. The combined
8 GB budget, system-wide network isolation, physical audio quality,
live microphone revocation and sustained power use remain unverified.
