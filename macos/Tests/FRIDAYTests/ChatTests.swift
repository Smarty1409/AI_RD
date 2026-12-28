import AppKit
import Darwin
import Testing
@testable import FRIDAY

@MainActor
@Suite("Native text conversation", .serialized)
struct ChatTests {
    private func waitFor(_ condition: () -> Bool) async throws {
        for _ in 0..<350 {
            if condition() { return }
            try await Task.sleep(for: .milliseconds(20))
        }
        throw IPCError.timeout
    }

    private func connect() async throws -> AppDelegate {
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

    private func ask(_ text: String, _ app: AppDelegate) async throws -> ChatLine {
        app.state.draft = text
        app.sendText()
        let id = try #require(app.state.pending)
        #expect(app.state.messages.last?.id == id)
        #expect(app.state.messages.last?.text == text)
        #expect(app.state.messages.last?.role == .user)
        try await waitFor { app.state.pending == nil }
        return try #require(app.state.messages.last)
    }

    @Test("Return in the actual AppKit field submits through the native worker")
    func nativeField() async throws {
        let app = try await connect()
        defer { app.shutDown() }
        let window = try #require(app.assistantWindow())
        let content = try #require(window.contentView)
        window.makeKeyAndOrderFront(nil)
        content.layoutSubtreeIfNeeded()
        func input(_ parent: NSView) -> NSTextField? {
            if let field = parent as? NSTextField, field.isEditable { return field }
            return parent.subviews.lazy.compactMap { input($0) }.first
        }
        try await waitFor { input(content) != nil }
        let field = try #require(input(content))
        try #require(window.makeFirstResponder(field))
        let editor = try #require(field.currentEditor() as? NSTextView)
        editor.insertText("Hello, FRIDAY!", replacementRange: NSRange(location: 0, length: 0))
        try await waitFor { app.state.draft == "Hello, FRIDAY!" }
        editor.insertNewline(nil)
        try await waitFor { app.state.messages.last?.role == .assistant }
        #expect(app.state.messages.first?.text == "Hello, FRIDAY!")
        #expect(app.state.messages.count == 2)
        #expect(app.state.draft.isEmpty)
        content.layoutSubtreeIfNeeded()
        #expect(content.bounds.width >= content.fittingSize.width)
        #expect(content.bounds.height >= content.fittingSize.height)
    }

    @Test("Real worker, native transcript, multi-turn planning and execution refusal")
    func conversation() async throws {
        let app = try await connect()
        defer { app.shutDown() }
        let pid = try #require(app.workerPID)
        let window = try #require(app.assistantWindow())
        #expect(window.contentView != nil)
        let intro = try await ask("Hello, FRIDAY", app)
        #expect(intro.role == .assistant && intro.text.contains("FRIDAY"))
        let question = try await ask("Summarize the sine or pendulum sample", app)
        #expect(question.role == .clarification && question.text.contains("Which sample"))
        let plan = try await ask("pendulum", app)
        #expect(plan.role == .assistant && plan.text.contains("pendulum measurements"))
        let refusal = try await ask("run", app)
        #expect(refusal.text.contains("can’t approve"))
        let next = try await ask("check AI_RD", app)
        #expect(next.text.contains("Check VS Code"))
        let followup = try await ask("open it", app)
        #expect(followup.text.contains("Open AI_RD") && followup.text.contains("Nothing has been run"))
        let memory = try await ask("What is my preferred sample?", app)
        #expect(memory.text.contains("permission"))
        #expect(app.workerPID == pid)
        #expect(app.state.messages.count == 14)
    }

    @Test("New chat clears visible and worker state")
    func newChat() async throws {
        let app = try await connect()
        defer { app.shutDown() }
        let pid = try #require(app.workerPID)
        _ = try await ask("Check AI_RD", app)
        app.resetConversation()
        #expect(app.state.messages.isEmpty && !app.state.canSend)
        try await waitFor { app.state.canSend }
        #expect(app.workerPID != pid)
        let new = try await ask("repeat the plan", app)
        #expect(new.text.contains("no previous plan"))
    }

    @Test("Invalid input, secret filtering, one pending request and stale response rejection")
    func localValidation() throws {
        let state = ShellState(permission: .denied)
        state.draft = "Hello"
        #expect(state.beginTurn() == nil)
        state.reportWorker(.ready)
        for bad in [" ", "first\nsecond", String(repeating: "x", count: 401), "password synthetic-only"] {
            state.draft = bad
            #expect(state.beginTurn() == nil)
            #expect(state.pending == nil)
            #expect(state.messages.last?.role == .problem)
        }
        #expect(!state.messages.contains { $0.text.contains("synthetic-only") })
        state.draft = "Check AI_RD"
        let request = try #require(state.beginTurn())
        state.draft = "Open it"
        #expect(state.beginTurn() == nil)
        state.finishTurn(UUID(), result: .reply("unrelated"))
        #expect(state.pending == request.id)
        state.resetChat()
        state.reportWorker(.ready)
        state.finishTurn(request.id, result: .reply("stale"))
        #expect(!state.messages.contains { $0.text == "stale" || $0.text == "unrelated" })
    }

    @Test("Unsupported input gives a visible error without ending the conversation")
    func unsupported() async throws {
        let app = try await connect()
        defer { app.shutDown() }
        let pid = app.workerPID
        let problem = try await ask("Open AI_RD; echo invalid", app)
        #expect(problem.role == .problem)
        let help = try await ask("help", app)
        #expect(help.role == .assistant && help.text.contains("preview"))
        #expect(app.workerPID == pid)
    }

    @Test("Cancel while Python is suspended invalidates pending work and resumes on a fresh worker")
    func cancel() async throws {
        let app = try await connect()
        defer { app.shutDown() }
        let pid = try #require(app.workerPID)
        try #require(kill(pid, SIGSTOP) == 0)
        app.state.draft = "Summarize a sample"
        app.sendText()
        let pending = try #require(app.state.pending)
        try await Task.sleep(for: .milliseconds(120))
        let start = ContinuousClock.now
        app.resetConversation()
        #expect(start.duration(to: .now) < .milliseconds(250))
        #expect(app.state.pending == nil && app.state.messages.last?.role == .notice)
        try await waitFor { app.state.canSend }
        #expect(app.workerPID != pid)
        #expect(kill(pid, 0) == -1 && errno == ESRCH)
        app.state.finishTurn(pending, result: .reply("stale"))
        #expect(app.state.messages.last?.role == .notice)
        let intro = try await ask("Hello", app)
        #expect(intro.role == .assistant)
    }

    @Test("Mid-turn crash drops context, reports interruption and never resends")
    func recovery() async throws {
        let app = try await connect()
        defer { app.shutDown() }
        let pid = try #require(app.workerPID)
        _ = try await ask("check AI_RD", app)
        try #require(kill(pid, SIGSTOP) == 0)
        app.state.draft = "open it"
        app.sendText()
        try await Task.sleep(for: .milliseconds(100))
        try #require(kill(pid, SIGKILL) == 0)
        try await waitFor { app.state.canSend && app.workerPID != pid }
        #expect(app.state.messages.last?.role == .problem)
        #expect(app.state.messages.filter { $0.text == "open it" }.count == 1)
        let new = try await ask("repeat the plan", app)
        #expect(new.text.contains("no previous plan"))
    }

    @Test("Emergency Stop is independent of Python during a conversation")
    func stopBlocked() async throws {
        let app = try await connect()
        defer { app.shutDown() }
        let pid = try #require(app.workerPID)
        try #require(kill(pid, SIGSTOP) == 0)
        app.state.draft = "Check AI_RD"
        app.sendText()
        let id = try #require(app.state.pending)
        try await Task.sleep(for: .milliseconds(100))
        let start = ContinuousClock.now
        app.stop()
        #expect(start.duration(to: .now) < .milliseconds(250))
        app.state.finishTurn(id, result: .reply("late"))
        #expect(app.state.messages.isEmpty && app.state.pending == nil)
        #expect(!app.state.canSend)
        try await waitFor { app.workerPID == nil }
        #expect(app.state.worker == .stopped)
        #expect(app.state.recordingStatus == "Not recording")
    }
}
