import AVFoundation
import Observation

struct ChatLine: Identifiable, Equatable {
    enum Role: String {
        case user = "You"
        case assistant = "FRIDAY"
        case clarification = "FRIDAY · Clarification"
        case problem = "Request error"
        case notice = "Session"
    }
    let id: UUID
    let role: Role
    let text: String
}

enum MicrophonePermission: String {
    case undetermined = "Not determined"
    case authorized = "Allowed"
    case denied = "Denied"
    case restricted = "Restricted"
    case unknown = "Unknown"

    init(_ status: AVAuthorizationStatus) {
        switch status {
        case .notDetermined: self = .undetermined
        case .authorized: self = .authorized
        case .denied: self = .denied
        case .restricted: self = .restricted
        @unknown default: self = .unknown
        }
    }

    // Reading status never prompts or enables capture.
    static func current() -> Self {
        Self(AVCaptureDevice.authorizationStatus(for: .audio))
    }
}

@MainActor @Observable
final class ShellState {
    enum Phase: String {
        case ready = "Ready"
        case stopped = "Emergency stop active"
        case quitting = "Shutting down"
    }

    private(set) var phase = Phase.ready
    var permission: MicrophonePermission

    private(set) var worker = WorkerStatus.offline
    var workerStatus: String { worker.rawValue }
    var draft = ""
    private(set) var messages: [ChatLine] = []
    private(set) var pending: UUID?
    private(set) var proposal: ActionProposal?
    private(set) var executing: String?
    private(set) var cancelRequested = false
    var canSend: Bool { phase == .ready && worker == .ready && pending == nil && proposal == nil && mic == .off }

    func beginDecision(_ plan: ActionProposal, approve: Bool) -> UUID? {
        guard phase == .ready, worker == .ready, pending == nil, plan == proposal else { return nil }
        proposal = nil
        let id = UUID()
        pending = id
        executing = approve && !plan.expired ? plan.plan : nil
        return id
    }

    func requestCancel() {
        if executing != nil { cancelRequested = true }
    }

    private func append(_ role: ChatLine.Role, _ text: String, id: UUID = UUID()) {
        messages.append(ChatLine(id: id, role: role, text: text))
        if messages.count > 60 { messages.removeFirst(messages.count - 60) }
    }

    func beginTurn() -> (id: UUID, text: String)? {
        guard canSend else { return nil }
        let text = draft.trimmingCharacters(in: .whitespaces)
        guard (1...400).contains(text.unicodeScalars.count),
              text.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }),
              !text.allSatisfy(\.isWhitespace) else {
            append(.problem, "Enter one line with 1 to 400 characters.")
            return nil
        }
        // Avoid retaining likely secrets in the on-screen transcript. Python
        // independently applies the existing memory policy before planning.
        guard text.range(of: #"(?i)pass(word|phrase|wd|code)|\bpwd\b|token|secret|credential|(api|access|private)[ _-]?key|bearer|cookie|auth|sessionid|ssh|keychain|\b(pin|otp|keys?)\b|sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA[0-9A-Z]|-----BEGIN "#,
                         options: .regularExpression) == nil else {
            draft = ""
            append(.problem, "Please leave passwords, keys and other credentials out of chat.")
            return nil
        }
        let id = UUID()
        pending = id
        draft = ""
        append(.user, text, id: id)
        return (id, text)
    }

    func finishTurn(_ id: UUID, result: ChatResult) {
        guard phase == .ready, worker == .ready, pending == id else { return }
        pending = nil
        executing = nil
        defer { cancelRequested = false }
        switch result {
        case .proposal(let plan):
            proposal = plan
            append(.assistant, "Review this one-time request. No action has run.")
        case .notice(let text):
            append(.notice, cancelRequested && !text.hasPrefix("Canceled")
                   ? "Cancellation requested. Check the target before retrying." : text)
        case .reply(let text): append(.assistant, text)
        case .clarification(let text): append(.clarification, text)
        case .error(let text): append(.problem, text)
        }
    }

    func resetChat() {
        guard phase == .ready else { return }
        if pending != nil {
            append(.notice, "Canceled. The next message starts a fresh conversation.")
        } else {
            messages.removeAll()
        }
        pending = nil
        proposal = nil
        executing = nil
        cancelRequested = false
        draft = ""
        worker = .starting
    }

    func reportWorker(_ status: WorkerStatus) {
        guard phase == .ready else { return }
        if worker == .ready && status != .ready {
            append(.problem, executing != nil ? "Connection lost. The action outcome is unknown. Check before retrying."
                   : pending == nil
                   ? "The worker session ended. Earlier messages are no longer in context."
                   : "The worker disconnected. Your last request was interrupted and won’t be retried.")
            pending = nil
            proposal = nil
            executing = nil
            cancelRequested = false
        }
        worker = status
    }

    enum MicPhase { case off, permission, checking, starting, recording, transcribing }
    var mic = MicPhase.off
    var inputStatus: String {
        switch mic {
        case .off, .permission: "Disabled"
        case .checking: "Checking"
        case .starting, .recording: "One take"
        case .transcribing: "Processing"
        }
    }
    var recordingStatus: String { mic == .recording ? "Listening" : "Not recording" }
    func voiceNotice(_ text: String) {
        if phase == .ready { append(.notice, text) }
    }

    @ObservationIgnored private var stopHandlers: [@MainActor () -> Void] = []

    init(permission: MicrophonePermission) {
        self.permission = permission
    }

    // Only synchronous local cleanup belongs here. Never wait on a worker.
    func onStop(_ handler: @escaping @MainActor () -> Void) {
        guard phase == .ready else {
            handler()
            return
        }
        stopHandlers.append(handler)
    }

    func emergencyStop() {
        guard phase == .ready else { return }
        phase = .stopped
        mic = .off
        worker = .stopped
        pending = nil
        proposal = nil
        executing = nil
        cancelRequested = false
        draft = ""
        messages.removeAll()
        let handlers = stopHandlers
        stopHandlers.removeAll()
        for handler in handlers { handler() }
    }

    func prepareToQuit() {
        emergencyStop()
        phase = .quitting
    }
}
