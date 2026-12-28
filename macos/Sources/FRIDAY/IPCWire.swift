import Darwin
import Foundation

enum IPCError: Error {
    case invalid, closed, timeout, transport
}

typealias Fields = [String: IPCValue]

enum IPCValue: Equatable, Encodable, Sendable {
    case object(Fields), array([IPCValue]), string(String), integer(Int), number(Double), bool(Bool)

    func encode(to encoder: Encoder) throws {
        var value = encoder.singleValueContainer()
        switch self {
        case .object(let x): try value.encode(x)
        case .array(let x): try value.encode(x)
        case .string(let x): try value.encode(x)
        case .integer(let x): try value.encode(x)
        case .number(let x): try value.encode(x)
        case .bool(let x): try value.encode(x)
        }
    }
}

// Keyed JSONDecoder containers can hide duplicate keys. Read the structure before
// building dictionaries and preserve the distinction between 1, 1.0 and true.
// This is a restricted wire grammar. Null and arbitrary JSON are not messages.
private struct WireJSON {
    let bytes: [UInt8]
    var index = 0

    mutating func message() throws -> Fields {
        guard case let .object(fields) = try value(depth: 0), next() == nil else {
            throw IPCError.invalid
        }
        return fields
    }

    private mutating func next() -> UInt8? {
        while index < bytes.count {
            switch bytes[index] {
            case 9, 10, 13, 32: index += 1
            default: return bytes[index]
            }
        }
        return nil
    }

    private mutating func take(_ byte: UInt8) -> Bool {
        guard next() == byte else { return false }
        index += 1
        return true
    }

    private mutating func string() throws -> String {
        guard take(34) else { throw IPCError.invalid }
        let start = index - 1
        while index < bytes.count {
            let byte = bytes[index]
            index += 1
            if byte == 34 {
                guard let decoded = try? JSONDecoder().decode(String.self, from: Data(bytes[start..<index]))
                else { throw IPCError.invalid }
                return decoded
            }
            if byte < 32 { throw IPCError.invalid }
            if byte == 92 { index += 1 }
        }
        throw IPCError.invalid
    }

    private mutating func value(depth: Int) throws -> IPCValue {
        guard depth <= 5, let first = next() else { throw IPCError.invalid }
        if take(123) { // {
            var fields: Fields = [:]
            if take(125) { return .object(fields) }
            repeat {
                let key = try string()
                guard fields.count < 6, fields[key] == nil, take(58) else { throw IPCError.invalid }
                fields[key] = try value(depth: depth + 1)
            } while take(44)
            guard take(125) else { throw IPCError.invalid }
            return .object(fields)
        }
        if take(91) { // [
            var items: [IPCValue] = []
            if take(93) { return .array(items) }
            repeat {
                guard items.count < 128 else { throw IPCError.invalid }
                items.append(try value(depth: depth + 1))
            } while take(44)
            guard take(93) else { throw IPCError.invalid }
            return .array(items)
        }
        if first == 34 { return .string(try string()) }
        let start = index
        while index < bytes.count && ![9, 10, 13, 32, 44, 93, 125].contains(bytes[index]) {
            index += 1
        }
        let token = String(decoding: bytes[start..<index], as: UTF8.self)
        switch token {
        case "true": return .bool(true)
        case "false": return .bool(false)
        default:
            guard token.wholeMatch(of: /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/) != nil
            else { throw IPCError.invalid }
            if let i = Int(token) { return .integer(i) }
            guard let x = Double(token), x.isFinite else { throw IPCError.invalid }
            return .number(x)
        }
    }
}

/// Synchronous transport for a single owner off the UI thread. Takes ownership
/// of the parent's two pipe ends. A deadline covers the entire header and body.
final class IPCWire {
    static let maxBody = 65_536
    private let reader: FileHandle
    private let writer: FileHandle
    private let timeout: TimeInterval
    private var closed = false

    init(reader: FileHandle, writer: FileHandle, timeout: TimeInterval = 5) throws {
        self.reader = reader
        self.writer = writer
        self.timeout = timeout
        guard timeout > 0, timeout <= 60, reader.fileDescriptor != writer.fileDescriptor
        else { throw IPCError.invalid }
        for fd in [reader.fileDescriptor, writer.fileDescriptor] {
            var info = stat()
            let flags = fcntl(fd, F_GETFL)
            guard flags >= 0, fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFIFO,
                  fcntl(fd, F_SETFD, FD_CLOEXEC) == 0,
                  fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 else { throw IPCError.transport }
        }
        // A disconnected child must not terminate the app with SIGPIPE.
        guard fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1) == 0 else { throw IPCError.transport }
    }

    deinit { close() }

    func close() {
        guard !closed else { return }
        closed = true
        try? writer.close()
        try? reader.close()
    }

    private func transfer(_ buffer: UnsafeMutableRawBufferPointer, writing: Bool, until: TimeInterval) throws {
        let fd = (writing ? writer : reader).fileDescriptor
        var item = pollfd(fd: fd, events: Int16(writing ? POLLOUT : POLLIN), revents: 0)
        var offset = 0
        while offset < buffer.count {
            let remaining = until - ProcessInfo.processInfo.systemUptime
            guard remaining > 0 else { throw IPCError.timeout }
            let ready = poll(&item, 1, Int32(ceil(remaining * 1000)))
            if ready < 0 && errno == EINTR { continue }
            guard ready != 0 else { throw IPCError.timeout }
            guard ready > 0, let address = buffer.baseAddress?.advanced(by: offset)
            else { throw IPCError.transport }
            let count = writing ? Darwin.write(fd, address, buffer.count - offset)
                                : Darwin.read(fd, address, buffer.count - offset)
            if count < 0 && (errno == EAGAIN || errno == EINTR) { continue }
            guard count > 0 else { throw IPCError.transport }
            offset += count
        }
    }

    func read(discovering: Bool = false) throws -> Fields {
        guard !closed else { throw IPCError.closed }
        // Allow the bounded (12 s) read-only signature lookup to finish.
        let deadline = ProcessInfo.processInfo.systemUptime + (discovering ? max(timeout, 15) : timeout)
        var header = [UInt8](repeating: 0, count: 4)
        try header.withUnsafeMutableBytes { try transfer($0, writing: false, until: deadline) }
        let size = header.reduce(0) { ($0 << 8) | Int($1) }
        guard (1...Self.maxBody).contains(size) else { throw IPCError.invalid }
        var bytes = [UInt8](repeating: 0, count: size)
        try bytes.withUnsafeMutableBytes { try transfer($0, writing: false, until: deadline) }
        guard String(bytes: bytes, encoding: .utf8) != nil else { throw IPCError.invalid }
        var decoder = WireJSON(bytes: bytes)
        return try decoder.message()
    }

    func write(_ fields: Fields) throws {
        guard !closed else { throw IPCError.closed }
        let body = try JSONEncoder().encode(fields)
        guard (1...Self.maxBody).contains(body.count) else { throw IPCError.invalid }
        var size = UInt32(body.count).bigEndian
        var frame = withUnsafeBytes(of: &size) { Data($0) }
        frame.append(body)
        let deadline = ProcessInfo.processInfo.systemUptime + timeout
        try frame.withUnsafeMutableBytes { try transfer($0, writing: true, until: deadline) }
    }
}
