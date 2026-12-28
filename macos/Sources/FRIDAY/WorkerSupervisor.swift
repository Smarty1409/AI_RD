import Darwin
import Foundation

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

    // Queue-confined. No conversations, actions, approvals or retry queue.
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

    func start() {
        queue.async {
            guard !self.started else { return }
            self.started = true
            self.connect()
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
