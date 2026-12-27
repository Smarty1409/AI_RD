# ADR 0007 — Short local speech sessions with keyboard approval

## Decision

Use the Mac's installed US English [SpeechTranscriber](https://developer.apple.com/documentation/speech/speechtranscriber)
through [SpeechAnalyzer](https://developer.apple.com/videos/play/wwdc2025/277/).
Use the installed macOS `say` voices for responses. The voice command builds
a short-lived Swift helper in the private executor directory. This keeps
audio and native framework failures outside the Python planner. It also
adds first-use compilation time to each session.

[whisper.cpp](https://github.com/ggml-org/whisper.cpp) offers portable local
recognition. On this Mac it would require another binary and model assets.
The installed Apple recognizer allowed a measured offline path without an
install. We did not benchmark whisper.cpp or establish which recognizer
is more accurate. Speech requires a compatible Mac, SDK and installed
assets. Existing text and numerical commands do not acquire these requirements.

## Trust boundary

Audio is untrusted. Use a fresh keypress, a checkout-bound microphone grant
and [macOS capture permission](https://developer.apple.com/documentation/avfoundation/requesting-authorization-to-capture-and-save-media)
for one bounded take. File mode skips microphone access. Keep the microphone
closed during recognition, planning and speech output. Match the optional
wake phrase at the start of the transcript. This avoids an always-running
listener and its ambient privacy and power costs. It cannot wake a sleeping
computer or identify a speaker.

Use the established conversation planner and permission engine. A recognized
command can propose a plan or answer a clarification. Only a typed review
in an interactive terminal can approve the plan. The permission engine
revalidates the relevant grants and memory revisions before dispatch and
during execution. Keep native diagnostics, recorded sound and transcripts
out of FRIDAY's durable logs. Speak short, controlled messages. Verified
task history remains subject to the separate memory permission.

## Consequences

Users need a keyboard. Confidence and signal gates can reject valid requests,
and a confident error can still produce a misleading preview. The operator
must check the actual target and every step. A persistent listener, spoken
authentication, cloud fallback and cross-device routing remain out of scope.
See the [Stage 12 results and live check](../stage12.md).
