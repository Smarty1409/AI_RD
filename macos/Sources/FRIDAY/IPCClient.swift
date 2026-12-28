import Foundation

struct IPCEvent: Equatable {
    let requestID: String
    let kind: String
    let payload: Fields
}

private extension Fields {
    func exact(_ keys: String...) throws {
        guard keys.count == count, keys.allSatisfy({ self[$0] != nil }) else { throw IPCError.invalid }
    }

    func string(_ key: String) throws -> String {
        guard case .string(let value) = self[key] else { throw IPCError.invalid }
        return value
    }

    func checkText() throws {
        let text = try string("text").unicodeScalars
        guard (1...400).contains(text.count), text.contains(where: { !$0.properties.isWhitespace }),
              text.allSatisfy({ $0.value >= 32 && !(127...159).contains($0.value) })
        else { throw IPCError.invalid }
    }

    func checkSubmission() throws {
        switch try string("source") {
        case "text": try exact("source", "text")
        case "voice":
            try exact("source", "text", "confidence")
            guard case .array(let scores) = self["confidence"], (1...128).contains(scores.count)
            else { throw IPCError.invalid }
            for score in scores {
                switch score {
                case .number(let x) where x.isFinite && (0...1).contains(x): break
                case .integer(let i) where i == 0 || i == 1: break
                default: throw IPCError.invalid
                }
            }
        default: throw IPCError.invalid
        }
        try checkText()
    }

    func checkPreview() throws {
        try exact("plan_id", "approval_id", "approval_required", "steps")
        guard self["approval_required"] == .bool(true), case .array(let steps) = self["steps"],
              (1...4).contains(steps.count) else { throw IPCError.invalid }
        var seen = Set<[String]>()
        for item in steps {
            guard case .object(let step) = item else { throw IPCError.invalid }
            let operation = try step.string("operation")
            if operation == "app.open" {
                try step.exact("operation", "target", "identity")
                guard try step.string("identity").wholeMatch(of: /[a-f0-9]{64}/) != nil
                else { throw IPCError.invalid }
            } else {
                try step.exact("operation", "target")
            }
            let target = try step.string("target")
            switch (operation, target) {
            case ("vscode.preflight", "AI_RD"), ("vscode.open_folder", "AI_RD"),
                 ("research.inspect", "pendulum"), ("research.inspect", "sine"): break
            case ("app.open", _), ("web.open", _):
                guard steps.count == 1, ActionTarget(operation: operation, target: target) != nil
                else { throw IPCError.invalid }
            default: throw IPCError.invalid
            }
            guard seen.insert([operation, target]).inserted else { throw IPCError.invalid }
        }
    }
}

/// One serial caller per channel. Schema and correlation checks never grant
/// permission or establish that an operation took place.
final class IPCClient {
    private struct Request {
        let id: String
        let kind: String
        let subject: String?
    }

    private let wire: IPCWire
    private var session = UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "")
    private var ids = Set<String>()
    private var incoming = 0
    private var outgoing = 0
    private var pending: Request?
    private var preview: (plan: String, approval: String, deadline: TimeInterval)?
    private var started = false
    private var canceling = false
    private(set) var closed = false

    /// Configure only the transport. The caller is responsible for validating
    /// and starting the child. Foundation closes the child's ends in the parent.
    static func attach(to child: Process, timeout: TimeInterval = 5) throws -> IPCClient {
        guard !child.isRunning else { throw IPCError.invalid }
        let commands = Pipe()
        let events = Pipe()
        let client = try IPCClient(reader: events.fileHandleForReading,
                                   writer: commands.fileHandleForWriting, timeout: timeout)
        child.standardInput = commands
        child.standardOutput = events
        return client
    }

    init(reader: FileHandle, writer: FileHandle, timeout: TimeInterval = 5) throws {
        wire = try IPCWire(reader: reader, writer: writer, timeout: timeout)
        ids.insert(session)
    }

    func close() {
        closed = true
        preview = nil
        pending = nil
        wire.close()
    }

    private func reserve(_ id: String) throws {
        guard id.utf8.count == 32, id.wholeMatch(of: /[a-f0-9]{32}/) != nil,
              ids.insert(id).inserted else { throw IPCError.invalid }
    }

    @discardableResult
    func send(_ kind: String, _ body: Fields = [:], requestID: UUID = UUID()) throws -> String {
        guard !closed else { throw IPCError.closed }
        do {
            let id = requestID.uuidString.lowercased().replacingOccurrences(of: "-", with: "")
            try reserve(id)
            guard outgoing < 4096 else { throw IPCError.invalid }
            try prepare(id, kind, body)
            outgoing += 1
            try wire.write([
                "version": .integer(1), "session_id": .string(session), "request_id": .string(id),
                "sequence": .integer(outgoing), "type": .string(kind), "payload": .object(body),
            ])
            if kind == "session.shutdown" { close() }
            return id
        } catch {
            close()
            throw error
        }
    }

    private func prepare(_ id: String, _ kind: String, _ body: Fields) throws {
        if outgoing == 0 {
            guard kind == "session.hello" else { throw IPCError.invalid }
            try body.exact()
            pending = Request(id: id, kind: kind, subject: nil)
            return
        }
        guard incoming > 0 else { throw IPCError.invalid }
        if kind == "session.shutdown" {
            try body.exact()
            return
        }
        if kind == "task.cancel" {
            try body.exact("task_id")
            guard pending?.kind == "plan.approve", try body.string("task_id") == pending?.subject,
                  !canceling else { throw IPCError.invalid }
            canceling = true
            return
        }
        guard pending == nil else { throw IPCError.invalid }
        var subject: String?
        switch kind {
        case "session.ping": try body.exact()
        case "conversation.submit":
            try body.checkSubmission()
            preview = nil
        case "plan.approve", "plan.reject":
            guard let plan = preview, try body.string("plan_id") == plan.plan else { throw IPCError.invalid }
            preview = nil
            if kind == "plan.reject" {
                try body.exact("plan_id")
                return
            }
            try body.exact("plan_id", "approval_id")
            guard try body.string("approval_id") == plan.approval,
                  ProcessInfo.processInfo.systemUptime < plan.deadline else { throw IPCError.invalid }
            subject = plan.plan
        case "permission.status", "permission.request", "permission.revoke":
            try body.exact("scope")
            let scope = try body.string("scope")
            guard ["workspace", "research", "microphone", "memory.read", "memory.write"].contains(scope)
            else { throw IPCError.invalid }
            subject = scope
            if kind != "permission.status" { preview = nil }
        default: throw IPCError.invalid
        }
        pending = Request(id: id, kind: kind, subject: subject)
    }

    func receive(discovering: Bool = false) throws -> IPCEvent {
        guard !closed else { throw IPCError.closed }
        do {
            guard let request = pending, incoming < 4096 else { throw IPCError.invalid }
            let fields = try wire.read(discovering: discovering && request.kind == "conversation.submit")
            try fields.exact("version", "session_id", "request_id", "sequence", "type", "payload")
            incoming += 1
            guard fields["version"] == .integer(1), fields["session_id"] == .string(session),
                  fields["sequence"] == .integer(incoming), fields["request_id"] == .string(request.id),
                  case .object(let body) = fields["payload"] else { throw IPCError.invalid }
            let kind = try fields.string("type")
            if try isTerminal(request, kind, body) {
                started = false
                canceling = false
                pending = nil
            }
            return IPCEvent(requestID: request.id, kind: kind, payload: body)
        } catch {
            close()
            throw error
        }
    }

    private func isTerminal(_ request: Request, _ kind: String, _ body: Fields) throws -> Bool {
        switch (request.kind, kind) {
        case ("session.hello", "session.ready"):
            try body.exact("session_id")
            let fresh = try body.string("session_id")
            try reserve(fresh)
            session = fresh
        case (_, "protocol.error"):
            try body.exact("code")
            guard request.kind != "session.hello", !started,
                  ["denied", "unavailable", "invalid_state"].contains(try body.string("code"))
            else { throw IPCError.invalid }
        case ("session.ping", "session.pong"): try body.exact()
        case ("conversation.submit", "conversation.reply"), ("conversation.submit", "conversation.clarify"):
            try body.exact("text")
            try body.checkText()
        case ("conversation.submit", "plan.preview"):
            try body.checkPreview()
            let plan = try body.string("plan_id")
            let approval = try body.string("approval_id")
            try reserve(plan)
            try reserve(approval)
            preview = (plan, approval, ProcessInfo.processInfo.systemUptime + 300)
        case ("permission.status", "permission.changed"), ("permission.request", "permission.changed"),
             ("permission.revoke", "permission.changed"):
            try body.exact("scope", "allowed")
            guard try body.string("scope") == request.subject, case .bool = body["allowed"]
            else { throw IPCError.invalid }
        case ("plan.approve", _):
            try body.exact("task_id")
            guard try body.string("task_id") == request.subject else { throw IPCError.invalid }
            switch kind {
            case "task.started" where !started:
                started = true
                return false
            case "task.progress" where started: return false
            case "task.failed", "task.canceled": break
            case "task.unknown" where started: break
            case "task.verified" where started && !canceling: break
            default: throw IPCError.invalid
            }
        default: throw IPCError.invalid
        }
        return true
    }
}

enum AppReviewFailure: Error { case changed }

struct ActionProposal: Equatable, Sendable {
    let plan: String
    let approval: String
    let target: ActionTarget
    let app: InstalledApp?
    var title: String { app.map { "Open " + $0.name } ?? target.title }
    var details: String { app?.details ?? target.details }
    var evidence: String {
        guard let app else { return target.evidence }
        return "Verified \(app.name) is running. Window readiness hasn’t been checked."
    }
    let deadline: ContinuousClock.Instant
    let expires: Date
    var expired: Bool { ContinuousClock.now >= deadline || Date() >= expires }

    init(event: IPCEvent, text: String, lifetime: Int = 60) throws {
        let body = event.payload
        try body.checkPreview()
        guard event.kind == "plan.preview", body["approval_required"] == .bool(true),
              case .string(let plan) = body["plan_id"], case .string(let approval) = body["approval_id"],
              case .array(let steps) = body["steps"], steps.count == 1,
              case .object(let step) = steps[0],
              case .string(let operation) = step["operation"], case .string(let name) = step["target"],
              let target = ActionTarget(operation: operation, target: name), target.matches(text)
        else { throw IPCError.invalid }
        if case .application(let query) = target {
            // Independently resolve the original instruction. Never display or
            // approve a path, publisher or app label supplied by the worker.
            guard case .found(let match) = AppRegistry.resolve(query),
                  step["identity"] == .string(match.token) else { throw AppReviewFailure.changed }
            app = match
        } else {
            app = nil
        }
        self.plan = plan
        self.approval = approval
        self.target = target
        deadline = .now + .seconds(lifetime)
        expires = Date().addingTimeInterval(TimeInterval(lifetime))
    }
}
