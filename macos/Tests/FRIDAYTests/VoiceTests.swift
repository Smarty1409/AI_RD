import AppKit
import Testing
@testable import FRIDAY

@MainActor private final class FakeSource: TakeSource {
    var usable = true
    var frames: Int? = 0
    var starts = 0
    var live = false
    var transcript = Transcript(text: "Friday, open Calculator.", confidence: [1, 0.95])
    var delay = Duration.zero
    func available() async -> Bool { usable }
    func start() { starts += 1; live = true }
    func stop() { live = false }
    func recognize() async throws -> Transcript {
        #expect(!live)
        try? await Task.sleep(for: delay)
        return transcript
    }
}

@MainActor private final class Fixture {
    let state = ShellState(permission: .authorized)
    let source = FakeSource()
    var allowed = true
    var permission = MicrophonePermission.authorized
    var results: [String] = []
    lazy var voice = VoiceInput(state: state, permission: { [unowned self] in permission },
        make: { [unowned self] in source }, permit: { [unowned self] op, callback in
            callback(op != .end && allowed)
        }, changed: {}, submit: { [unowned self] name, _ in results.append(name) })
    init() {
        state.reportWorker(.ready)
        state.onStop { [weak self] in self?.voice.cancel() }
    }
}

@MainActor @Suite("Native push to talk", .serialized)
struct VoiceTests {
    private func wait(_ test: () -> Bool) async throws {
        for _ in 0..<250 {
            if test() { return }
            try await Task.sleep(for: .milliseconds(20))
        }
        throw IPCError.timeout
    }

    @Test("One click cannot show listening before the first live samples")
    func capture() async throws {
        let f = Fixture()
        f.voice.begin()
        f.voice.begin()
        try await wait { f.state.mic == .starting }
        #expect(f.source.starts == 1 && f.state.recordingStatus == "Not recording")
        #expect(!f.state.canSend)
        f.source.frames = 128
        try await wait { f.state.mic == .recording }
        #expect(f.state.recordingStatus == "Listening")
        f.voice.finish()
        #expect(!f.source.live && f.state.recordingStatus == "Not recording")
        try await wait { f.state.canSend }
        #expect(f.results == ["open Calculator."])
    }

    @Test("Missing assets, OS denial, worker refusal and typed drafts never start input")
    func denied() async throws {
        for mode in 0...3 {
            let f = Fixture()
            if mode == 0 { f.permission = .denied }
            if mode == 1 { f.allowed = false }
            if mode == 2 { f.source.usable = false }
            if mode == 3 { f.state.draft = "Don't replace this" }
            f.voice.begin()
            try await wait { f.state.mic == .off }
            #expect(f.source.starts == 0 && f.results.isEmpty)
        }
    }

    @Test("Cancel, revocation, disconnect, engine loss and Emergency Stop discard the take")
    func revoked() async throws {
        for mode in 0...5 {
            let f = Fixture()
            f.source.frames = 128
            f.voice.begin()
            try await wait { f.state.mic == .recording }
            switch mode {
            case 0: f.voice.cancel()
            case 1: f.state.emergencyStop()
            case 2: f.permission = .denied
            case 3: f.state.reportWorker(.disconnected)
            case 4: f.source.frames = nil
            default: f.allowed = false
            }
            if mode < 2 { #expect(!f.source.live) }
            try await wait { f.state.mic == .off }
            #expect(!f.source.live && f.results.isEmpty)
            #expect(f.state.recordingStatus == "Not recording")
        }
    }

    @Test("Cancellation drops late recognition even when the source ignores task cancellation")
    func stale() async throws {
        let f = Fixture()
        f.source.frames = 1024
        f.source.delay = .seconds(2)
        f.voice.begin()
        try await wait { f.state.mic == .recording }
        f.voice.finish()
        try await Task.sleep(for: .milliseconds(30))
        f.voice.cancel()
        try await Task.sleep(for: .milliseconds(50))
        #expect(f.state.canSend && f.results.isEmpty)
    }

    @Test("No samples time out without ever claiming live input")
    func noSamples() async throws {
        let f = Fixture()
        f.voice.begin()
        try await wait { f.state.canSend }
        #expect(!f.source.live && f.results.isEmpty)
        #expect(f.state.messages.last?.text.contains("audio stopped") == true)
    }

    @Test("Bounded signal, transcript and confidence gates")
    func quality() {
        #expect(!usable([Float](repeating: 0, count: 16000), rate: 16000))
        #expect(!usable([Float](repeating: .nan, count: 16000), rate: 16000))
        #expect(Transcript(text: "Hey Friday, open AI underscore RD in V S Code", confidence: [1]).command
                == "open AI_RD in VS Code")
        for values: [Double] in [[], [.nan], [0.71], [1, 1, 1, 0.1], [1.1], Array(repeating: 1, count: 129)] {
            #expect(Transcript(text: "Open Calculator", confidence: values).command == nil)
        }
    }

    @Test("Signed worker accepts one voice turn, asks for native review, never executes on speech")
    func signedWorker() async throws {
        _ = NSApplication.shared
        let app = AppDelegate()
        defer { app.shutDown() }
        app.startWorker(bundle: WorkerLaunch.checkout.appendingPathComponent("build/verification/FRIDAY.app"))
        try await wait { app.state.canSend }
        // The tests never request OS access or touch a microphone.
        app.state.draft = "Open Calculator"
        app.sendText(scores: [1])
        try await wait { app.state.canSend }
        #expect(app.state.messages.last?.role == .problem)
        let source = FakeSource()
        source.frames = 100
        let injected = app.makeVoice(permission: { .authorized }, make: { source })
        injected.begin()
        try await wait { app.state.mic == .recording }
        injected.finish()
        try await wait { app.state.proposal != nil }
        let plan = try #require(app.state.proposal)
        #expect(plan.app?.identifier == "com.apple.calculator")
        #expect(app.state.executing == nil)
        app.decide(plan, approve: false)
        try await wait { app.state.canSend }
        #expect(app.state.messages.last?.text.contains("Declined") == true)
    }
}
