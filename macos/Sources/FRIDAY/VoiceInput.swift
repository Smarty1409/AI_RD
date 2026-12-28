@preconcurrency import AVFoundation
import Speech

/// Audio stays in Swift. Only a bounded transcript and confidence values can
/// cross the existing IPC channel. The CLI uses the same tap and recognizer.
@MainActor protocol TakeSource: AnyObject {
    func available() async -> Bool
    func start() throws
    var frames: Int? { get }
    func stop()
    func recognize() async throws -> Transcript
}

@MainActor final class LocalTake: TakeSource {
    private var engine: AVAudioEngine?
    private var clip: Clip?
    private var rate = 0.0

    func available() async -> Bool {
        guard #available(macOS 26, *), SpeechTranscriber.isAvailable else { return false }
        return await SpeechTranscriber.installedLocales.contains { $0.identifier == "en_US" }
    }

    func start() throws {
        guard MicrophonePermission.current() == .authorized else { throw VoiceError.denied }
        let audio = AVAudioEngine()
        let input = audio.inputNode
        let format = input.outputFormat(forBus: 0)
        rate = format.sampleRate
        guard format.channelCount > 0, (8000...192000).contains(rate),
              format.commonFormat == .pcmFormatFloat32, !format.isInterleaved else { throw VoiceError.input }
        let data = Clip(Int(rate) * 7)
        try installInputTap(input, format: format, clip: data)
        clip = data
        engine = audio
        do { try audio.start() } catch { stop(); throw error }
    }

    var frames: Int? { engine?.isRunning == true ? clip?.frameCount : nil }

    func stop() {
        guard let audio = engine else { return }
        engine = nil
        audio.stop()
        audio.inputNode.removeTap(onBus: 0)
    }

    func recognize() async throws -> Transcript {
        guard #available(macOS 26, *), engine == nil, let clip else { throw VoiceError.unavailable }
        let values = clip.snapshot()
        self.clip = nil
        return try await Self.decode(values, rate: rate)
    }

    @available(macOS 26, *)
    nonisolated static func decode(_ values: [Float], rate: Double) async throws -> Transcript {
        try Task.checkCancellation()
        guard (8000...192000).contains(rate), usable(values, rate: rate) else { throw VoiceError.input }
        return try await transcribe(values, rate: rate)
    }
}

extension Transcript {
    var command: String? {
        guard (1...128).contains(confidence.count),
              confidence.allSatisfy({ (0.20...1).contains($0) }),
              confidence.reduce(0, +) / Double(confidence.count) >= 0.72,
              (1...400).contains(text.unicodeScalars.count),
              text.rangeOfCharacter(from: .controlCharacters) == nil else { return nil }
        let cleaned = text.trimmingCharacters(in: .whitespaces)
            .replacingOccurrences(of: "’", with: "'")
            .replacing(/(?i)^(?:hey +)?friday[,.!]? +/, with: "")
            .replacing(/(?i)\ba[ .]*i(?: underscore |[ .]*)r[ .]*d\b/, with: "AI_RD")
            .replacing(/(?i)\bv[ .]*s[ .]+code\b/, with: "VS Code")
        return cleaned.isEmpty ? nil : cleaned
    }
}

/// Exactly one finite take per click. All callbacks belong to a specific take.
/// The stop path never schedules a worker operation before stopping local audio.
@MainActor final class VoiceInput {
    typealias Permit = (WorkerSupervisor.MicCommand, @escaping @Sendable (Bool) -> Void) -> Void
    let state: ShellState
    private let permission: () -> MicrophonePermission
    private let make: () -> TakeSource
    private let permit: Permit
    private let changed: () -> Void
    private let submit: (String, [Double]) -> Void
    private var id: UUID?
    private var audio: TakeSource?
    private var work: Task<Void, Never>?
    private var monitor: Task<Void, Never>?
    private var deadline = ContinuousClock.now
    private var lastFrame = ContinuousClock.now
    private var count = 0
    private var lastPermit = ContinuousClock.now
    private var checking = false

    init(state: ShellState, permission: @escaping () -> MicrophonePermission = { .current() },
         make: @escaping () -> TakeSource = { LocalTake() }, permit: @escaping Permit,
         changed: @escaping () -> Void, submit: @escaping (String, [Double]) -> Void) {
        self.state = state
        self.permission = permission
        self.make = make
        self.permit = permit
        self.changed = changed
        self.submit = submit
    }

    private func phase(_ value: ShellState.MicPhase) {
        state.mic = value
        changed()
    }

    func begin() {
        guard state.canSend, state.draft.isEmpty, id == nil else { return }
        state.permission = permission()
        let token = UUID()
        id = token
        if state.permission == .undetermined {
            phase(.permission)
            work = Task { [weak self] in
                _ = await AVCaptureDevice.requestAccess(for: .audio)
                guard let self, self.id == token else { return }
                self.state.permission = self.permission()
                self.cancel(self.state.permission == .authorized ? "Microphone allowed. Press Talk when ready."
                            : "Microphone access is off. You can still type.")
            }
            return
        }
        guard state.permission == .authorized else {
            cancel("Microphone access is off. Review FRIDAY in System Settings → Privacy & Security → Microphone.")
            return
        }
        phase(.checking)
        deadline = .now + .seconds(6)
        checking = false
        let source = make()
        audio = source
        monitor = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(50))
                guard let self, self.id == token else { return }
                self.tick(token)
            }
        }
        work = Task { [weak self] in
            let available = await source.available()
            guard let self, self.id == token else { return }
            guard available else { self.cancel("On-device US English recognition is unavailable. Please type."); return }
            self.check(.request, token)
        }
    }

    private func check(_ operation: WorkerSupervisor.MicCommand, _ token: UUID) {
        checking = true
        permit(operation) { [weak self] allowed in
            Task { @MainActor [weak self] in
                guard let self, self.id == token else { return }
                self.checking = false
                guard allowed, self.state.worker == .ready, self.permission() == .authorized else {
                    self.cancel("Microphone permission ended. The take was discarded.")
                    return
                }
                self.lastPermit = .now
                if operation == .request, self.state.mic == .checking, let audio = self.audio {
                    do {
                        try audio.start()
                        self.count = 0
                        self.lastFrame = .now
                        self.deadline = .now + .seconds(7)
                        self.phase(.starting)
                    } catch { self.cancel("Couldn’t start the microphone. Check the input device or type.") }
                }
            }
        }
    }

    private func tick(_ token: UUID) {
        state.permission = permission()
        guard state.permission == .authorized, state.phase == .ready, state.worker == .ready else {
            cancel("Input permission or connection lost. The take was discarded.")
            return
        }
        let now = ContinuousClock.now
        if now >= deadline {
            if state.mic == .recording { finish() }
            else { cancel("Voice input timed out. Try again or type.") }
            return
        }
        guard state.mic == .starting || state.mic == .recording else { return }
        guard let frames = audio?.frames, now < lastPermit + .seconds(1) else {
            cancel("Audio input or authorization stopped. Please try again.")
            return
        }
        if frames > count {
            count = frames
            lastFrame = now
            if state.mic == .starting { phase(.recording) }
        } else if now > lastFrame + (count == 0 ? .seconds(2) : .milliseconds(350)) {
            cancel("Microphone audio stopped. Please try again.")
            return
        }
        if !checking, now > lastPermit + .milliseconds(250) { check(.check, token) }
    }

    func finish() {
        guard state.mic == .recording, let token = id, let audio else { return }
        audio.stop()
        phase(.transcribing)
        deadline = .now + .seconds(11)
        work = Task { [weak self] in
            let transcript = try? await audio.recognize()
            guard let self, self.id == token else { return }
            guard let transcript, let command = transcript.command,
                  self.permission() == .authorized, self.state.worker == .ready else {
                self.cancel("I didn’t catch that clearly. Try another take or type the request.")
                return
            }
            self.clear()
            self.submit(command, transcript.confidence)
        }
    }

    private func clear() {
        id = nil
        audio?.stop()
        audio = nil
        monitor?.cancel()
        monitor = nil
        work?.cancel()
        work = nil
        phase(.off)
    }

    func cancel(_ message: String? = nil) {
        guard id != nil else { return }
        let release = state.mic != .permission
        clear()
        if release { permit(.end) { _ in } }
        if let message { state.voiceNotice(message) }
    }
}
