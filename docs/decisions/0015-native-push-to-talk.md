# ADR 0015 — User-started local voice input

A click starts one short English command. No ambient listener, wake detector,
spoken approval, speech output, model download or remote recognition service
is involved. FRIDAY uses the installed US English Apple SpeechTranscriber
on macOS 26 or newer. Typed input remains available without speech assets.

## Safety and lifetime

- The hardened app declares the [Apple audio input entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.device.audio-input)
  and microphone purpose string. Only **Allow mic** requests a macOS decision.
  It does not start capture. macOS controls the permission separately.
- **Talk** requires an empty composer, no pending turn or decision, and a
  ready worker. The native request gets one session-bound, checkout-bound
  authorization through the v1 microphone permission messages. This
  expires in 25 seconds, is consumed by a voice turn and never grants
  persistent CLI microphone access. A permission revision or worker
  disconnect invalidates it. Existing CLI grants remain separate.
- Swift checks authorization and audio progress every 50 ms and requests
  a worker check about every 250 ms during capture. A one-second worker
  response watchdog, a no-samples watchdog and a seven-second take limit
  bound capture. The menu and window show Listening only after live samples
  arrive. **Finish** closes input before analysis. **Cancel**, window
  close, minimize, hiding the app, stopping and quitting drop the take.
  The local stop path does not wait for IPC. Late results are ignored.
- The shared Swift tap, signal checks and analyzer live in
  `src/friday/speech.swift`. SwiftPM compiles the same source through the
  tracked LocalSpeech.swift link. Only the standalone CLI helper gets its
  own main entry point. No microphone audio is written to disk by FRIDAY.
  Speech processing has an 11-second result deadline. Framework cleanup
  can outlast cancellation, with capture already closed.
- Swift and Python each require finite confidence scores in [0.20, 1],
  average at least 0.72, and at most 128 scores. The speech adapter handles
  a leading Friday greeting and spoken technical spellings. A good score
  cannot guarantee the correct target. The transcript goes to the ordinary
  conversation and review pipeline. A spoken yes cannot approve a launch.
  A separate native click on the resolved identity remains necessary.

FRIDAY displays accepted text in the current session. The existing audit can
retain an application's requested name and fingerprint for accepted plans.
It records the native permission request separately, without recording
the audio or a full transcript. No microphone control is exposed to the
planner, remote devices or a model provider.
