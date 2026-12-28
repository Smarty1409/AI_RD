import AppKit
import Darwin
import Testing
@testable import FRIDAY

@Suite("One-time native decisions", .serialized)
@MainActor
struct ActionTests {
    private func proposal(_ operation: String, _ target: String, _ text: String, lifetime: Int = 60,
                          identity: String? = nil) throws -> ActionProposal {
        var step: Fields = ["operation": .string(operation), "target": .string(target)]
        if let identity { step["identity"] = .string(identity) }
        else if operation == "app.open", case .found(let match) = AppRegistry.resolve(target) {
            step["identity"] = .string(match.token)
        }
        let body: Fields = [
            "plan_id": .string(String(repeating: "a", count: 32)),
            "approval_id": .string(String(repeating: "b", count: 32)),
            "approval_required": .bool(true),
            "steps": .array([.object(step)]),
        ]
        return try ActionProposal(event: IPCEvent(requestID: "fixture", kind: "plan.preview", payload: body),
                                  text: text, lifetime: lifetime)
    }

    private func waitFor(_ condition: () -> Bool) async throws {
        for _ in 0..<350 {
            if condition() { return }
            try await Task.sleep(for: .milliseconds(20))
        }
        throw IPCError.timeout
    }

    private func connected() async throws -> AppDelegate {
        _ = NSApplication.shared
        let app = AppDelegate()
        app.startWorker(bundle: WorkerLaunch.checkout.appendingPathComponent("build/verification/FRIDAY.app"))
        do {
            try await waitFor { app.state.canSend }
            return app
        } catch {
            app.shutDown()
            throw error
        }
    }

    @Test("An arbitrary response cannot substitute another action or target")
    func substitution() throws {
        let valid = try proposal("vscode.open_folder", "AI_RD", "Open my AI_RD project in VS Code")
        #expect(valid.target == .workspace)
        for (op, target, text) in [
            ("app.open", "/tmp/Terminal.app", "Open /tmp/Terminal.app"),
            ("app.open", "Calculator", "Open TextEdit"),
            ("app.open", "Calculator", "Open Calculator then open TextEdit"),
            ("vscode.open_folder", "AI_RD", "Open it"),
            ("vscode.open_folder", "AI_RD", "Pleaſe open AI_RD in VS Code"),
            ("vscode.open_folder", "/tmp", "Open AI_RD in VS Code"),
            ("web.open", "https://example.com", "Open https://apple.com"),
            ("web.open", "https://example.com", "Check a website"),
            ("research.inspect", "sine", "Inspect sine"),
        ] {
            #expect(throws: IPCError.invalid) { try proposal(op, target, text) }
        }
    }

    @Test("App review rejects a malformed or mismatched identity")
    func mismatchedIdentity() {
        #expect(throws: IPCError.invalid) {
            try proposal("app.open", "Calculator", "Open Calculator", identity: "invalid")
        }
        #expect(throws: AppReviewFailure.changed) {
            try proposal("app.open", "Calculator", "Open Calculator", identity: String(repeating: "0", count: 64))
        }
    }

    @Test("Only simple, explicitly requested HTTPS addresses are eligible")
    func urlPolicy() {
        #expect(ActionTarget.validWebsite("https://example.com/Path/to/page.html"))
        for url in ["http://example.com", "file:///tmp", "https://localhost", "https://10.0.0.1",
                    "https://user@site.com", "https://site.com:80", "https://host.local",
                    "https://example.org?query", "https://xn--sample.com", "https://site.org/%20",
                    "https://site.org#section", "https://site.org/../secret", "https://site.org\\admin",
                    "https://example.org//abc", "https://example.org/" + String(repeating: "x", count: 201)] {
            #expect(!ActionTarget.validWebsite(url))
        }
    }

    @Test("Local gate consumes a preview once and blocks stale responses")
    func localGate() throws {
        let state = ShellState(permission: .denied)
        state.reportWorker(.ready)
        state.draft = "Open Calculator"
        let turn = try #require(state.beginTurn())
        let plan = try proposal("app.open", "Calculator", "Open Calculator")
        state.finishTurn(turn.id, result: .proposal(plan))
        #expect(!state.canSend)
        let id = try #require(state.beginDecision(plan, approve: true))
        #expect(state.beginDecision(plan, approve: true) == nil)
        #expect(state.executing == plan.plan)
        state.requestCancel()
        state.finishTurn(id, result: .notice(plan.target.evidence))
        #expect(state.messages.last?.text.contains("Cancellation requested") == true)
        #expect(state.canSend)
    }

    @Test("Expired or disconnected decisions cannot authorize a launch")
    func expired() throws {
        let state = ShellState(permission: .denied)
        state.reportWorker(.ready)
        state.draft = "Open Calculator"
        let turn = try #require(state.beginTurn())
        let expired = try proposal("app.open", "Calculator", "Open Calculator", lifetime: -1)
        state.finishTurn(turn.id, result: .proposal(expired))
        #expect(expired.expired)
        _ = state.beginDecision(expired, approve: true)
        #expect(state.executing == nil)
        state.reportWorker(.disconnected)
        state.reportWorker(.ready)
        #expect(state.beginDecision(expired, approve: true) == nil)
    }

    @Test("Signed worker previews local and external requests, with no effects on decline")
    func decline() async throws {
        let app = try await connected()
        defer { app.shutDown() }
        _ = try #require(app.assistantWindow())
        for (text, expected) in [
            ("Open Calculator", ActionTarget.application("Calculator")),
            ("Open TextEdit", .application("TextEdit")),
            ("Open https://example.org/guide", .website("https://example.org/guide")),
        ] {
            app.state.draft = text
            app.sendText()
            try await waitFor { app.state.pending == nil }
            let plan = try #require(app.state.proposal)
            #expect(plan.target == expected)
            #expect(!app.state.canSend && app.state.executing == nil)
            app.decide(plan, approve: false)
            try await waitFor { app.state.canSend }
            #expect(app.state.messages.last?.text.contains("Declined") == true)
            #expect(app.state.beginDecision(plan, approve: true) == nil)
        }
    }

    @Test("Emergency Stop discards a live approval and prevents any further dispatch")
    func stop() async throws {
        let app = try await connected()
        defer { app.shutDown() }
        app.state.draft = "Open Calculator"
        app.sendText()
        try await waitFor { app.state.proposal != nil }
        let plan = try #require(app.state.proposal)
        app.stop()
        #expect(app.state.proposal == nil)
        #expect(app.state.beginDecision(plan, approve: true) == nil)
        try await waitFor { app.workerPID == nil }
        #expect(app.state.worker == .stopped)
    }

    @Test("Signed worker resolves installed apps and missing names without dispatch")
    func installedApps() async throws {
        let app = try await connected()
        defer { app.shutDown() }
        for name in ["WhatsApp", "my browser", "Chrome", "Safari", "VS Code", "Discord", "Spotify",
                     "MissingFRIDAYApp123456"] {
            // Signature scans can take longer than a live input watchdog.
            // Keep the shared AppKit actor responsive, as the supervisor does.
            let resolution = await Task.detached { AppRegistry.resolve(name) }.value
            app.state.draft = "FRIDAY, open \(name)."
            app.sendText()
            try await waitFor { app.state.pending == nil }
            #expect(app.state.executing == nil)
            if case .found(let expected) = resolution {
                let plan = try #require(app.state.proposal)
                #expect(plan.app == expected)
                #expect(plan.details.contains(expected.identifier))
                #expect(plan.details.contains(expected.url.path))
                app.decide(plan, approve: false)
                try await waitFor { app.state.canSend }
            } else {
                #expect(app.state.proposal == nil)
                #expect(app.state.messages.last?.role == .clarification)
            }
        }
    }

    @Test("Crash invalidates a visible proposal, with no replay after restart")
    func crash() async throws {
        let app = try await connected()
        defer { app.shutDown() }
        app.state.draft = "Open Calculator"
        app.sendText()
        try await waitFor { app.state.proposal != nil }
        let plan = try #require(app.state.proposal)
        let pid = try #require(app.workerPID)
        try #require(kill(pid, SIGKILL) == 0)
        try await waitFor { app.state.canSend && app.workerPID != pid }
        #expect(app.state.proposal == nil)
        #expect(app.state.beginDecision(plan, approve: true) == nil)
        #expect(app.state.messages.last?.role == .problem)
    }
}
