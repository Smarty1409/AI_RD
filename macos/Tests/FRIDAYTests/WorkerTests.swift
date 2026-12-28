import AppKit
import Darwin
import Foundation
import Testing
@testable import FRIDAY

private let candidate = WorkerLaunch.checkout.appendingPathComponent("build/verification/FRIDAY.app")

private final class Reports: @unchecked Sendable {
    private let lock = NSLock()
    private var events: [(WorkerStatus, pid_t?)] = []
    func add(_ status: WorkerStatus, _ pid: pid_t?) {
        lock.withLock { events.append((status, pid)) }
    }
    var statuses: [WorkerStatus] { lock.withLock { events.map(\.0) } }
    var ready: [pid_t] { lock.withLock { events.compactMap(\.1) } }
}

private func eventually(_ condition: () -> Bool) async throws {
    for _ in 0..<300 {
        if condition() { return }
        try await Task.sleep(for: .milliseconds(20))
    }
    throw IPCError.timeout
}

@Suite("Production worker", .serialized)
struct WorkerTests {
    @Test("Pinned interpreter, isolated environment and actual v1 worker")
    func productionChannel() throws {
        let process = try WorkerLaunch(bundle: candidate).process()
        #expect(process.executableURL?.path == WorkerLaunch.checkout.appendingPathComponent(".venv/bin/python").path)
        #expect(process.environment == ["PATH": "/usr/bin:/bin"])
        #expect(process.currentDirectoryURL?.path == "/")
        #expect(process.arguments == ["-I", "-S", "-B",
                                     candidate.appendingPathComponent("Contents/Resources/worker_bootstrap.py").path])
        let channel = try IPCClient.attach(to: process)
        try process.run()
        defer {
            channel.close()
            if process.isRunning { process.terminate() }
        }
        let pid = process.processIdentifier
        try channel.send("session.hello")
        #expect(try channel.receive().kind == "session.ready")
        for _ in 0..<12 {
            let request = try channel.send("session.ping")
            #expect(try channel.receive() == IPCEvent(requestID: request, kind: "session.pong", payload: [:]))
        }
        // The same request that was unavailable in 14A.3 now returns only a
        // text preview. It must never create an approval or a verified event.
        let id = try channel.send("conversation.submit", [
            "source": .string("text"), "text": .string("Open my AI_RD project in VS Code")
        ])
        let response = try channel.receive()
        #expect(response.kind == "conversation.reply" && response.requestID == id)
        guard case .string(let preview) = response.payload["text"] else { throw IPCError.invalid }
        #expect(preview.contains("AI_RD") && preview.contains("Nothing has been run"))
        let denied: [(String, Fields)] = [
            ("conversation.submit", ["source": .string("voice"), "text": .string("Open my AI_RD project in VS Code"),
                                     "confidence": .array([.integer(1)])]),
            ("permission.request", ["scope": .string("workspace")]),
            ("permission.revoke", ["scope": .string("memory.read")]),
        ]
        for (kind, body) in denied {
            let request = try channel.send(kind, body)
            #expect(try channel.receive() == IPCEvent(requestID: request, kind: "protocol.error",
                                                     payload: ["code": .string("denied")]))
        }
        #expect(process.processIdentifier == pid && process.isRunning)
        try channel.send("session.shutdown")
        process.waitUntilExit()
        #expect(process.terminationStatus == 0)
        #expect(throws: IPCError.closed) { try channel.send("session.ping") }
    }

    @Test("Closing the parent pipes invalidates the session and ends the worker")
    func disconnection() throws {
        let process = try WorkerLaunch(bundle: candidate).process()
        let channel = try IPCClient.attach(to: process)
        try process.run()
        try channel.send("session.hello")
        _ = try channel.receive()
        try channel.send("session.ping")
        channel.close()
        #expect(throws: IPCError.closed) { try channel.receive() }
        process.waitUntilExit()
        #expect(process.terminationStatus == 2)
    }

    @Test("Unregistered app location fails closed without any retry")
    func identityFailure() async throws {
        let events = Reports()
        let worker = WorkerSupervisor(bundle: WorkerLaunch.checkout, report: events.add)
        worker.start()
        try await eventually { events.statuses.contains(.invalid) }
        #expect(events.statuses == [.starting, .invalid])
        #expect(events.ready.isEmpty)
        worker.stop(emergency: true)
    }

    @Test("Even with isolated flags the worker refuses unexpected Python environment variables")
    func contaminatedEnvironment() throws {
        let process = try WorkerLaunch(bundle: candidate).process()
        process.environment = ["PATH": "/usr/bin:/bin", "PYTHONPATH": "/untrusted"]
        let channel = try IPCClient.attach(to: process)
        try process.run()
        try channel.send("session.hello")
        #expect(throws: IPCError.self) { try channel.receive() }
        process.waitUntilExit()
        #expect(channel.closed)
        #expect(process.terminationStatus == 3)
    }

    @Test("Reject symbolic links, writable sources and directories used as files")
    func fileChecks() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? fm.removeItem(at: folder) }
        let file = folder.appendingPathComponent("module.py")
        let link = folder.appendingPathComponent("alias.py")
        try Data("pass".utf8).write(to: file)
        try WorkerLaunch.check(file, directory: false)
        try fm.createSymbolicLink(at: link, withDestinationURL: file)
        #expect(throws: WorkerLaunch.Failure.self) { try WorkerLaunch.check(link, directory: false) }
        #expect(throws: WorkerLaunch.Failure.self) { try WorkerLaunch.check(folder, directory: false) }
        try fm.setAttributes([.posixPermissions: 0o666], ofItemAtPath: file.path)
        #expect(throws: WorkerLaunch.Failure.self) { try WorkerLaunch.check(file, directory: false) }
    }

    @Test("Double start stays single, successive heartbeats use one PID and stop reaps it")
    func persistent() async throws {
        let events = Reports()
        let worker = WorkerSupervisor(bundle: candidate, timing: .init(interval: 0.08), report: events.add)
        worker.start()
        worker.start()
        defer { worker.stop(emergency: true) }
        try await eventually { events.ready.count >= 4 }
        let pid = try #require(events.ready.first)
        #expect(Set(events.ready) == [pid])
        #expect(events.statuses.filter { $0 == .starting }.count == 1)
        let clean = await withCheckedContinuation { continuation in
            worker.stop(emergency: false) { continuation.resume(returning: $0) }
        }
        #expect(clean)
        #expect(kill(pid, 0) == -1 && errno == ESRCH)
        worker.start()
        try await Task.sleep(for: .milliseconds(150))
        #expect(events.statuses.last == .stopped)
    }

    @Test("Emergency Stop returns locally while a worker is frozen during a read")
    func frozen() async throws {
        let events = Reports()
        let worker = WorkerSupervisor(bundle: candidate, timing: .init(interval: 0.08), report: events.add)
        worker.start()
        defer { worker.stop(emergency: true) }
        try await eventually { !events.ready.isEmpty }
        let pid = try #require(events.ready.first)
        try #require(kill(pid, SIGSTOP) == 0)
        try await Task.sleep(for: .milliseconds(200))
        let start = ContinuousClock.now
        worker.stop(emergency: true)
        #expect(start.duration(to: .now) < .milliseconds(250))
        try await eventually { events.statuses.last == .stopped }
        #expect(kill(pid, 0) == -1 && errno == ESRCH)
        #expect(!events.statuses.contains(.restarting))
    }

    @Test("Stop during recovery cancels a scheduled relaunch")
    func cancelBackoff() async throws {
        let events = Reports()
        let worker = WorkerSupervisor(bundle: candidate, timing: .init(interval: 0.05, backoff: [0.3]),
                                      report: events.add)
        worker.start()
        defer { worker.stop(emergency: true) }
        try await eventually { events.ready.count > 0 }
        let pid = try #require(events.ready.first)
        try #require(kill(pid, SIGKILL) == 0)
        try await eventually { events.statuses.contains(.restarting) }
        worker.stop(emergency: true)
        try await Task.sleep(for: .milliseconds(500))
        #expect(events.statuses.last == .stopped)
        #expect(events.statuses.filter { $0 == .starting }.count == 1)
    }

    @Test("Real delegate updates the menu, latches Stop and ignores stale readiness")
    @MainActor
    func nativeStatus() async throws {
        _ = NSApplication.shared
        let delegate = AppDelegate()
        let menu = delegate.makeMenu()
        defer { delegate.shutDown() }
        delegate.startWorker(bundle: candidate)
        delegate.startWorker(bundle: candidate)
        for _ in 0..<200 where delegate.state.worker != .ready {
            try await Task.sleep(for: .milliseconds(20))
        }
        #expect(menu.item(withTitle: "Worker · Ready") != nil)
        delegate.stop()
        delegate.state.reportWorker(.ready)
        delegate.startWorker(bundle: candidate)
        #expect(delegate.state.phase == .stopped)
        #expect(delegate.state.worker == .stopped)
        #expect(menu.item(withTitle: "Worker · Stopped") != nil)
        #expect(delegate.state.recordingStatus == "Not recording")
    }
}
