import Darwin
import Foundation
import Testing
@testable import FRIDAY

private let bootstrap = String(repeating: "a", count: 32)
private let firstID = String(repeating: "b", count: 32)
private let fresh = String(repeating: "c", count: 32)
private let plan = String(repeating: "d", count: 32)
private let approval = String(repeating: "e", count: 32)

private func message(_ kind: String, _ id: String, _ sequence: Int, session: String = fresh,
                     payload: Fields = [:]) -> Fields {
    ["version": .integer(1), "session_id": .string(session), "request_id": .string(id),
     "sequence": .integer(sequence), "type": .string(kind), "payload": .object(payload)]
}

private func framed(_ bytes: Data) -> Data {
    var size = UInt32(bytes.count).bigEndian
    return withUnsafeBytes(of: &size) { Data($0) } + bytes
}

private final class Peer {
    let process = Process()
    var requests: Pipe { process.standardInput as! Pipe }
    var events: Pipe { process.standardOutput as! Pipe }
    let client: IPCClient?

    init(raw: Bool = false) throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        process.executableURL = root.appendingPathComponent("scripts/test_macos.sh")
        process.arguments = ["--ipc-peer"]
        process.environment = ["PATH": "/usr/bin:/bin"]
        process.currentDirectoryURL = URL(fileURLWithPath: "/")
        if raw {
            client = nil
            process.standardInput = Pipe()
            process.standardOutput = Pipe()
        } else {
            client = try IPCClient.attach(to: process)
        }
        try process.run()
    }

    func finish() -> Int32 {
        try? requests.fileHandleForWriting.close()
        process.waitUntilExit()
        return process.terminationStatus
    }

    deinit {
        if process.isRunning { process.terminate() }
    }
}

@Suite("Private inherited pipes", .serialized)
struct CrossLanguageTests {
    @Test("Swift exchanges real frames with the isolated Python test peer")
    func roundTrip() throws {
        let peer = try Peer()
        let client = try #require(peer.client)
        let hello = try client.send("session.hello")
        let ready = try client.receive()
        #expect(ready.kind == "session.ready" && ready.requestID == hello)
        let ping = try client.send("session.ping")
        #expect(try client.receive() == IPCEvent(requestID: ping, kind: "session.pong", payload: [:]))
        let text = IPCValue.string("FRIDAY 👋 \"AI_RD\" \\ सीधा")
        for body: Fields in [
            ["source": .string("text"), "text": text],
            ["source": .string("voice"), "text": text, "confidence": .array([.number(0.96), .integer(1)])],
        ] {
            let id = try client.send("conversation.submit", body)
            #expect(try client.receive() == IPCEvent(requestID: id, kind: "conversation.clarify",
                                                   payload: ["text": text]))
        }
        try client.send("permission.request", ["scope": .string("workspace")])
        #expect(try client.receive().payload == ["code": .string("denied")])
        try client.send("session.shutdown")
        #expect(client.closed)
        #expect(peer.finish() == 0)
    }

    @Test("Python refuses invalid Swift frames without a reply")
    func malformed() throws {
        let hello = message("session.hello", firstID, 1, session: bootstrap)
        let valid = String(decoding: try JSONEncoder().encode(hello), as: UTF8.self)
        let duplicate = valid.replacingOccurrences(of: #""version":1"#, with: #""version":1,"v\u0065rsion":1"#)
        for frame in [Data([0, 1, 0, 1]), Data([0, 0, 0, 0]), Data([0, 0, 0]), framed(Data([255])),
                      framed(Data(duplicate.utf8))] {
            let peer = try Peer(raw: true)
            try peer.requests.fileHandleForWriting.write(contentsOf: frame)
            #expect(peer.finish() == 2)
            #expect(try peer.events.fileHandleForReading.readToEnd()?.isEmpty != false)
        }
    }

    @Test("Swift rejects a real Python ready replayed against a different hello")
    func replayedReady() throws {
        let peer = try Peer(raw: true)
        let wire = try IPCWire(reader: peer.events.fileHandleForReading, writer: peer.requests.fileHandleForWriting)
        try wire.write(message("session.hello", firstID, 1, session: bootstrap))
        let recorded = try wire.read()
        guard case .object(let body) = recorded["payload"], case .string(let issued) = body["session_id"]
        else { throw IPCError.invalid }
        try wire.write(message("session.shutdown", plan, 2, session: issued))
        #expect(peer.finish() == 0)
        let fixture = try Fixture()
        _ = try fixture.hello()
        try fixture.wire.write(recorded)
        fixture.rejected()
    }

    @Test("Replaying a hello cannot replay the following command into a fresh Python process")
    func priorConnection() throws {
        var previous: String?
        for attempt in 0...1 {
            let peer = try Peer(raw: true)
            let wire = try IPCWire(reader: peer.events.fileHandleForReading, writer: peer.requests.fileHandleForWriting)
            try wire.write(message("session.hello", firstID, 1, session: bootstrap))
            let ready = try wire.read()
            guard case .object(let body) = ready["payload"], case .string(let issued) = body["session_id"]
            else { throw IPCError.invalid }
            #expect(issued != previous)
            if previous == nil { previous = issued }
            try wire.write(message("session.ping", plan, 2, session: try #require(previous)))
            if attempt == 0 {
                #expect(try wire.read()["type"] == .string("session.pong"))
                // Same request ID, advanced sequence.
                try wire.write(message("session.ping", plan, 3, session: issued))
            }
            #expect(peer.finish() == 2)
            #expect(throws: IPCError.self) { try wire.read() }
        }
    }
}

private let submission: Fields = ["source": .string("text"), "text": .string("AI_RD")]
private let step = IPCValue.object(["operation": .string("vscode.open_folder"), "target": .string("AI_RD")])
private let preview: Fields = ["plan_id": .string(plan), "approval_id": .string(approval),
                               "approval_required": .bool(true), "steps": .array([step])]
private let approve: Fields = ["plan_id": .string(plan), "approval_id": .string(approval)]
private let task: Fields = ["task_id": .string(plan)]

/// The fake endpoint is deliberately allowed to violate the protocol.
private final class Fixture {
    let client: IPCClient
    let wire: IPCWire
    let output: FileHandle
    let input: FileHandle

    init(timeout: TimeInterval = 1) throws {
        let commands = Pipe()
        let events = Pipe()
        output = events.fileHandleForWriting
        input = commands.fileHandleForReading
        client = try IPCClient(reader: events.fileHandleForReading,
                               writer: commands.fileHandleForWriting, timeout: timeout)
        wire = try IPCWire(reader: input, writer: output)
    }

    func hello() throws -> Fields {
        let id = try client.send("session.hello")
        let request = try wire.read()
        guard case .string(let initial) = request["session_id"] else { throw IPCError.invalid }
        return message("session.ready", id, 1, session: initial, payload: ["session_id": .string(fresh)])
    }

    func connect() throws {
        try wire.write(hello())
        #expect(try client.receive().kind == "session.ready")
    }

    func submit() throws -> String {
        try connect()
        return try client.send("conversation.submit", submission)
    }

    func propose() throws {
        let id = try submit()
        try wire.write(message("plan.preview", id, 2, payload: preview))
        #expect(try client.receive().payload == preview)
    }

    func rejected() {
        #expect(throws: IPCError.self) { try client.receive() }
        #expect(client.closed)
        #expect(throws: IPCError.closed) { try client.send("session.hello") }
    }
}

@Suite("Swift IPC validation")
struct IPCValidationTests {
    @Test("Invalid sizes, encoding, truncation and empty input")
    func invalidFrames() throws {
        for data in [Data(), Data([0, 0]), Data([0, 0, 0, 10, 65]), Data([0, 0, 0, 0]),
                     Data([0, 1, 0, 1]), Data([255, 255, 255, 255]), framed(Data([255]))] {
            let fixture = try Fixture()
            _ = try fixture.hello()
            try fixture.output.write(contentsOf: data)
            try fixture.output.close()
            fixture.rejected()
        }
    }

    @Test("Reject oversize length without waiting for body and bound the whole frame deadline")
    func sizeAndStall() throws {
        let fixture = try Fixture(timeout: 0.03)
        _ = try fixture.hello()
        try fixture.output.write(contentsOf: Data([0, 1, 0, 1]))
        #expect(throws: IPCError.invalid) { try fixture.client.receive() }
        let partial = try Fixture(timeout: 0.03)
        _ = try partial.hello()
        try partial.output.write(contentsOf: Data([0, 0, 0, 10, 65]))
        #expect(throws: IPCError.timeout) { try partial.client.receive() }
        #expect(partial.client.closed)
    }

    @Test("Closed child input does not signal or crash the app")
    func disconnect() throws {
        let fixture = try Fixture()
        try fixture.input.close()
        #expect(throws: IPCError.transport) { try fixture.client.send("session.hello") }
        #expect(fixture.client.closed)
    }

    @Test("Regular files are not IPC transports")
    func nonPipe() throws {
        let file = try FileHandle(forReadingFrom: URL(fileURLWithPath: #filePath))
        defer { try? file.close() }
        #expect(throws: IPCError.transport) {
            try IPCClient(reader: file, writer: Pipe().fileHandleForWriting)
        }
    }

    @Test("Duplicate escaped keys, trailing bytes, wrong number tokens and syntax")
    func strictJSON() throws {
        let variants = ["1.0", "1e0", "1e999", "+1", "01", "true", "null", "NaN", "Infinity",
                        #"1,"v\u0065rsion":1"#, #"1,"version":1"#]
        for token in variants {
            let fixture = try Fixture()
            let fields = try fixture.hello()
            let good = String(decoding: try JSONEncoder().encode(fields), as: UTF8.self)
            let bad = good.replacingOccurrences(of: #""version":1"#, with: #""version":"# + token)
            #expect(good != bad)
            try fixture.output.write(contentsOf: framed(Data(bad.utf8)))
            fixture.rejected()
        }
        for mutation in ["{}", ",", ",}", "[[[[[[[[[[[[]]]]]]]]]]]]"] {
            let fixture = try Fixture()
            var body = try JSONEncoder().encode(fixture.hello())
            if mutation == ",}" { body.removeLast() }
            body.append(contentsOf: mutation.utf8)
            try fixture.output.write(contentsOf: framed(body))
            fixture.rejected()
        }
    }

    @Test("Duplicate nested names and invalid unicode")
    func nestedJSON() throws {
        for token in [#""ok","te\u0078t":"ok""#, #""\ud800""#, #""\udfff""#, #""\x41""#] {
            let fixture = try Fixture()
            let id = try fixture.submit()
            let event = message("conversation.reply", id, 2, payload: ["text": .string("ok")])
            let good = String(decoding: try JSONEncoder().encode(event), as: UTF8.self)
            let bad = good.replacingOccurrences(of: #""ok""#, with: token)
            try fixture.output.write(contentsOf: framed(Data(bad.utf8)))
            fixture.rejected()
        }
    }

    @Test("First response must be bound to this exact client hello")
    func handshakeValidation() throws {
        let changes: [Fields] = [
            ["version": .integer(2)], ["extra": .bool(true)], ["request_id": .string(firstID)],
            ["session_id": .string(bootstrap)], ["sequence": .integer(2)], ["type": .string("session.hello")],
            ["payload": .object(["session_id": .string("not an ID")])], ["payload": .array([])],
        ]
        for update in changes {
            let fixture = try Fixture()
            var response = try fixture.hello()
            response.merge(update) { _, new in new }
            try fixture.wire.write(response)
            fixture.rejected()
        }
        let fixture = try Fixture()
        var response = try fixture.hello()
        response["payload"] = .object(["session_id": try #require(response["session_id"])])
        try fixture.wire.write(response)
        fixture.rejected()
    }

    @Test("Replayed events, sequence gaps, another request, stale sessions and wrong direction")
    func correlation() throws {
        for change: Fields in [["sequence": .integer(2)], ["sequence": .integer(4)],
                       ["session_id": .string(bootstrap)], ["type": .string("session.ping")],
                       ["payload": .object(["unexpected": .bool(true)])], [:]] {
            let fixture = try Fixture()
            try fixture.connect()
            let old = try fixture.client.send("session.ping")
            try fixture.wire.write(message("session.pong", old, 2))
            _ = try fixture.client.receive()
            let id = try fixture.client.send("session.ping")
            var bad = message("session.pong", change.isEmpty ? old : id, 3)
            bad.merge(change) { _, new in new }
            try fixture.wire.write(bad)
            fixture.rejected()
        }
    }

    @Test("Malformed commands close locally before dispatch")
    func outgoing() throws {
        let invalid: [(String, Fields)] = [
            ("session.ready", [:]), ("shell.run", [:]), ("session.hello", [:]),
            ("plan.approve", approve), ("task.cancel", task), ("permission.request", ["scope": .string("*")]),
            ("conversation.submit", ["source": .string("text"), "text": .string("x\n")]),
            ("conversation.submit", ["source": .string("text"), "text": .string(String(repeating: "x", count: 401))]),
            ("conversation.submit", ["source": .string("text"), "text": .string(" ")]),
            ("conversation.submit", ["source": .string("voice"), "text": .string("ok")]),
        ]
        for (kind, body) in invalid {
            let fixture = try Fixture()
            try fixture.connect()
            #expect(throws: IPCError.invalid) { try fixture.client.send(kind, body) }
            #expect(fixture.client.closed)
            // The fixture uses a nonblocking descriptor. Wait for EOF instead
            // of letting a transient EAGAIN during concurrent launches fail
            // readToEnd(). A single byte of dispatch still fails this test.
            var fd = pollfd(fd: fixture.input.fileDescriptor, events: Int16(POLLIN), revents: 0)
            try #require(poll(&fd, 1, 1000) == 1)
            var byte: UInt8 = 0
            #expect(Darwin.read(fd.fd, &byte, 1) == 0)
        }
        for score in [IPCValue.bool(true), .number(.infinity), .number(.nan), .number(-0.5), .integer(2)] {
            let fixture = try Fixture()
            try fixture.connect()
            let body: Fields = ["source": .string("voice"), "text": .string("test"), "confidence": .array([score])]
            #expect(throws: IPCError.invalid) { try fixture.client.send("conversation.submit", body) }
        }
    }

    @Test("Reject unapproved completion, unsafe or repeated steps, invalid plan metadata")
    func proposalValidation() throws {
        let changes: [Fields] = [
            ["approval_required": .bool(false)], ["approval_required": .integer(1)],
            ["approval_id": .string(plan)], ["plan_id": .string(fresh)], ["steps": .array([])],
            ["steps": .array([step, step])],
            ["steps": .array([.object(["operation": .string("vscode.open_folder"), "target": .string("/tmp")])])],
            ["steps": .array([.object(["operation": .string("shell.run"), "target": .string("AI_RD")])])],
        ]
        for update in changes {
            let fixture = try Fixture()
            let id = try fixture.submit()
            let payload = preview.merging(update) { _, new in new }
            try fixture.wire.write(message("plan.preview", id, 2, payload: payload))
            fixture.rejected()
        }
        let fixture = try Fixture()
        let id = try fixture.submit()
        try fixture.wire.write(message("task.verified", id, 2, payload: task))
        fixture.rejected()
    }

    @Test("Single-use approvals, ordered lifecycle and coalesced frames")
    func taskEvents() throws {
        let fixture = try Fixture()
        try fixture.propose()
        let request = try fixture.client.send("plan.approve", approve)
        let kinds = ["task.started", "task.progress", "task.unknown"]
        var data = Data()
        for (index, kind) in kinds.enumerated() {
            data.append(framed(try JSONEncoder().encode(message(kind, request, 3 + index, payload: task))))
        }
        try fixture.output.write(contentsOf: data)
        for kind in kinds {
            #expect(try fixture.client.receive() == IPCEvent(requestID: request, kind: kind, payload: task))
        }
        #expect(throws: IPCError.invalid) { try fixture.client.send("plan.approve", approve) }
    }

    @Test("No verified event before start or after cancellation")
    func earlyCompletion() throws {
        for cancel in [false, true] {
            let fixture = try Fixture()
            try fixture.propose()
            let id = try fixture.client.send("plan.approve", approve)
            if cancel {
                try fixture.wire.write(message("task.started", id, 3, payload: task))
                _ = try fixture.client.receive()
                try fixture.client.send("task.cancel", task)
            }
            try fixture.wire.write(message("task.verified", id, cancel ? 4 : 3, payload: task))
            fixture.rejected()
        }
    }

    @Test("A rejection or permission change invalidates preview")
    func invalidation() throws {
        for kind in ["plan.reject", "permission.revoke"] {
            let fixture = try Fixture()
            try fixture.propose()
            if kind == "plan.reject" {
                try fixture.client.send(kind, ["plan_id": .string(plan)])
            } else {
                let id = try fixture.client.send(kind, ["scope": .string("workspace")])
                try fixture.wire.write(message("permission.changed", id, 3, payload: [
                    "scope": .string("workspace"), "allowed": .bool(false),
                ]))
                _ = try fixture.client.receive()
            }
            #expect(throws: IPCError.invalid) { try fixture.client.send("plan.approve", approve) }
        }
    }
}

@Suite("Frame boundaries")
struct FrameTests {
    @Test("Accept exactly 64 KiB across fragmented header and body reads")
    func maximum() async throws {
        let commands = Pipe()
        let events = Pipe()
        let client = try IPCClient(reader: events.fileHandleForReading, writer: commands.fileHandleForWriting)
        let id = try client.send("session.hello")
        let peer = try IPCWire(reader: commands.fileHandleForReading, writer: Pipe().fileHandleForWriting)
        let request = try peer.read()
        guard case .string(let initial) = request["session_id"] else { throw IPCError.invalid }
        let ready = message("session.ready", id, 1, session: initial, payload: ["session_id": .string(fresh)])
        var body = try JSONEncoder().encode(ready)
        body.append(Data(repeating: 32, count: 65536 - body.count))
        let frame = framed(body)
        let sender = events.fileHandleForWriting
        let sending = Task.detached {
            try sender.write(contentsOf: frame.prefix(1))
            try sender.write(contentsOf: frame.dropFirst(1).prefix(100))
            try sender.write(contentsOf: frame.dropFirst(101))
        }
        #expect(try client.receive().kind == "session.ready")
        try await sending.value
    }

    @Test("Refuse oversized writes and enforce a deadline even if the peer stops reading")
    func stalledWriter() throws {
        let fixture = try Fixture()
        #expect(throws: IPCError.invalid) {
            try fixture.wire.write(["large": .string(String(repeating: "a", count: 65536))])
        }
        let requests = Pipe()
        let replies = Pipe()
        let wire = try IPCWire(reader: requests.fileHandleForReading,
                               writer: replies.fileHandleForWriting, timeout: 0.05)
        _ = withExtendedLifetime((requests, replies)) {
            #expect(throws: IPCError.timeout) {
                for _ in 0..<20 {
                    try wire.write(["large": .string(String(repeating: "a", count: 32_768))])
                }
            }
        }
    }
}
