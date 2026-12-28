import Darwin
import Foundation

enum ChatResult: Equatable, Sendable {
    case reply(String), clarification(String), error(String)
    case proposal(ActionProposal), notice(String)
}

enum WorkerStatus: String, Sendable {
    case offline = "Not connected"
    case starting = "Starting"
    case ready = "Ready"
    case disconnected = "Disconnected"
    case timeout = "Timed out"
    case restarting = "Restarting"
    case invalid = "Validation failed"
    case unavailable = "Restart limit reached"
    case stopped = "Stopped"
}

/// Only the serial queue owns session state and touches IPC. The stop latch and
/// published child are lock-protected so Emergency Stop never waits for IPC.
final class WorkerSupervisor: @unchecked Sendable {
    struct Timing: Sendable {
        var interval: TimeInterval = 2
        var deadline: TimeInterval = 3
        var backoff: [TimeInterval] = [0.5, 2]
    }

    private let queue = DispatchQueue(label: "local.ai-rd.friday.worker", qos: .utility)
    private let launch: WorkerLaunch
    private let timing: Timing
    private let report: @Sendable (WorkerStatus, pid_t?) -> Void
    private let gate = NSLock()
    private var stopping = false
    private var emergency = false
    private var published: Process?

    private var canceledPlan: String?
    // Queue-confined. A proposal belongs to this client only.
    private var proposal: ActionProposal?
    private var started = false
    private var child: Process?
    private var client: IPCClient?
    private var retries = 0

    init(bundle: URL = Bundle.main.bundleURL, timing: Timing = Timing(),
         report: @escaping @Sendable (WorkerStatus, pid_t?) -> Void) {
        self.launch = WorkerLaunch(bundle: bundle)
        self.timing = timing
        self.report = report
    }

    private var active: Bool { gate.withLock { !stopping } }
    var workerPID: pid_t? { gate.withLock { published?.processIdentifier } }

    func start() {
        queue.async {
            guard !self.started else { return }
            self.started = true
            self.connect()
        }
    }

    enum MicCommand: String { case request = "permission.request", check = "permission.status", end = "permission.revoke" }

    func microphone(_ command: MicCommand, completion: @escaping @Sendable (Bool) -> Void) {
        let target = gate.withLock { stopping ? nil : published }
        queue.async {
            guard self.active, let target, target === self.child, let client = self.client,
                  self.proposal == nil else { completion(false); return }
            do {
                try client.send(command.rawValue, ["scope": .string("microphone")])
                let event = try client.receive()
                completion(self.active && event.kind == "permission.changed" && event.payload["allowed"] == .bool(true))
            } catch {
                self.failed(error)
                completion(false)
            }
        }
    }

    /// Only the shell can submit a turn. Bind to this child before queueing so
    /// that even a queued request can never migrate across a recovery.
    func submit(_ text: String, id: UUID, scores: [Double]? = nil,
                completion: @escaping @Sendable (ChatResult) -> Void) {
        let target = gate.withLock { stopping ? nil : published }
        queue.async {
            guard self.active, let target, target === self.child, let client = self.client else {
                completion(.error("The session ended. Please send a new request."))
                return
            }
            do {
                var packet: Fields = ["source": .string("text"), "text": .string(text)]
                if let scores {
                    packet["source"] = .string("voice")
                    packet["confidence"] = .array(scores.map(IPCValue.number))
                }
                let request = try client.send("conversation.submit", packet, requestID: id)
                let event = try client.receive(discovering: AppRegistry.query(text) != nil)
                guard self.active else { return }
                guard event.requestID == request else { throw IPCError.invalid }
                switch (event.kind, event.payload["text"]) {
                case ("plan.preview", _):
                    do {
                        let plan = try ActionProposal(event: event, text: text)
                        guard self.active else { return }
                        self.proposal = plan
                        completion(.proposal(plan))
                    } catch AppReviewFailure.changed {
                        guard let id = event.payload["plan_id"] else { throw IPCError.invalid }
                        try client.send("plan.reject", ["plan_id": id])
                        completion(.error("The installed app could not be confirmed. Request a fresh preview."))
                    }
                case ("conversation.reply", .string(let text)): completion(.reply(text))
                case ("conversation.clarify", .string(let text)): completion(.clarification(text))
                case ("protocol.error", _):
                    let denied = event.payload["code"] == .string("denied")
                    completion(.error(denied
                        ? "I can’t handle that request. Type help for supported tasks. Nothing ran."
                        : "Local planning is unavailable. Check the worker and try again."))
                default:
                    throw IPCError.invalid
                }
            } catch {
                self.failed(error)
                completion(.error("I lost the worker connection. Your message will not be retried."))
            }
        }
    }

    func cancel(_ plan: String) {
        gate.withLock { canceledPlan = plan }
    }

    private func canceled(_ plan: String) -> Bool {
        gate.withLock { stopping || canceledPlan == plan }
    }

    func decide(_ plan: ActionProposal, approve: Bool, completion: @escaping @Sendable (ChatResult) -> Void) {
        queue.async {
            guard self.active, let client = self.client, plan == self.proposal else {
                completion(.error("This preview is no longer current."))
                return
            }
            self.proposal = nil
            do {
                if !approve || plan.expired || self.canceled(plan.plan) {
                    try client.send("plan.reject", ["plan_id": .string(plan.plan)])
                    // A v1 rejection is one-way. Synchronize before accepting another turn.
                    try client.send("session.ping")
                    guard try client.receive().kind == "session.pong" else { throw IPCError.invalid }
                    completion(.notice(plan.expired ? "Approval expired. Nothing ran." : "Declined. Nothing ran."))
                    return
                }
                let request = try client.send("plan.approve", [
                    "plan_id": .string(plan.plan), "approval_id": .string(plan.approval)
                ])
                let limit = ContinuousClock.now + .seconds(23)
                var sentCancel = false
                while self.active {
                    guard ContinuousClock.now < limit else { throw IPCError.timeout }
                    let event = try client.receive()
                    guard event.requestID == request else { throw IPCError.invalid }
                    switch event.kind {
                    case "task.started", "task.progress":
                        if self.canceled(plan.plan) && !sentCancel {
                            try client.send("task.cancel", ["task_id": .string(plan.plan)])
                            sentCancel = true
                        }
                        continue
                    case "task.verified" where !self.canceled(plan.plan):
                        completion(.notice(plan.evidence))
                    case "task.canceled":
                        completion(.notice("Canceled before dispatch."))
                    case "task.failed", "protocol.error":
                        completion(.error("Action refused or failed before launch. Request a fresh preview."))
                    default:
                        completion(.error("Outcome unknown. Check the target before trying again."))
                    }
                    return
                }
            } catch {
                self.failed(error)
                completion(.error("Session ended. Outcome unknown. Nothing will be retried."))
            }
        }
    }

    func stop(emergency: Bool, completion: @escaping @Sendable (Bool) -> Void = { _ in }) {
        let target = gate.withLock {
            stopping = true
            self.emergency = self.emergency || emergency
            return emergency ? published : nil
        }
        if let target, target.isRunning {
            // A stopped or hung process cannot service a shutdown frame.
            _ = kill(target.processIdentifier, SIGKILL)
        }
        queue.async {
            let process = self.child
            let reaped = self.disconnect(graceful: !self.gate.withLock { self.emergency })
            self.report(reaped ? .stopped : .unavailable, nil)
            completion(reaped && (process == nil || (process?.terminationReason == .exit &&
                                                    process?.terminationStatus == 0)))
        }
    }

    private func connect() {
        guard active else { return }
        report(.starting, nil)
        let process: Process
        do {
            process = try launch.process()
        } catch {
            report(.invalid, nil)
            return  // never retry an installation or identity failure
        }
        guard active else { return }
        do {
            let channel = try IPCClient.attach(to: process, timeout: timing.deadline)
            try process.run()
            child = process
            client = channel
            gate.withLock { published = process }
            guard active else { return } // a concurrent stop already enqueued cleanup
            try channel.send("session.hello")
            guard try channel.receive().kind == "session.ready" else { throw IPCError.invalid }
            try heartbeat()
        } catch {
            failed(error)
        }
    }

    private func heartbeat() throws {
        guard active, let client, let child else { return }
        guard child.isRunning else { throw IPCError.transport }
        try client.send("session.ping")
        guard try client.receive().kind == "session.pong", child.isRunning else { throw IPCError.invalid }
        guard active else { return }
        report(.ready, child.processIdentifier)
        queue.asyncAfter(deadline: .now() + timing.interval) { [weak self] in
            guard let self else { return }
            do { try self.heartbeat() } catch { self.failed(error) }
        }
    }

    private func failed(_ error: Error) {
        // Dispose of the entire client (including any preview or pending ID).
        // A restart creates new pipes and a new handshake, never a replay.
        let process = child
        let reaped = disconnect(graceful: false)
        guard active else { return }
        if error as? IPCError == .invalid ||
            (process?.isRunning == false && process?.terminationStatus == 3) {
            report(.invalid, nil)
            return
        }
        report(error as? IPCError == .timeout ? .timeout : .disconnected, nil)
        guard reaped, retries < timing.backoff.count else {
            report(.unavailable, nil)
            return
        }
        let delay = timing.backoff[retries]
        retries += 1
        report(.restarting, nil)
        queue.asyncAfter(deadline: .now() + delay) { [weak self] in self?.connect() }
    }

    private func exited(_ process: Process, within seconds: TimeInterval) -> Bool {
        let limit = ProcessInfo.processInfo.systemUptime + seconds
        while process.isRunning && ProcessInfo.processInfo.systemUptime < limit { usleep(10_000) }
        return !process.isRunning
    }

    @discardableResult
    private func disconnect(graceful: Bool) -> Bool {
        proposal = nil
        if graceful, let client, !client.closed { _ = try? client.send("session.shutdown") }
        client?.close()
        client = nil
        guard let child else { return true }
        if !exited(child, within: graceful ? 0.6 : 0.1) {
            child.terminate()
            if !exited(child, within: 0.25) {
                _ = kill(child.processIdentifier, SIGKILL)
                guard exited(child, within: 1) else { return false }
            }
        }
        gate.withLock { published = nil }
        self.child = nil
        return true
    }
}
