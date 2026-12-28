import CryptoKit
import Darwin
import Foundation
import Security

/// Development builds are bound to their reviewed checkout and PSF installation.
/// There is no user-provided command, fallback interpreter or search path.
struct WorkerLaunch: Sendable {
    enum Failure: Error { case identity, source, interpreter }
    private struct Manifest: Decodable {
        let identity: String
        let root: String
        let runtime: String
        let files: [String: String]
    }

    static let checkout = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    let bundle: URL

    private func signature(_ path: URL, requirement: String) throws {
        var code: SecStaticCode?
        var policy: SecRequirement?
        guard SecStaticCodeCreateWithPath(path as CFURL, [], &code) == errSecSuccess,
              let code, SecRequirementCreateWithString(requirement as CFString, [], &policy) == errSecSuccess,
              let policy, SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSStrictValidate),
                                                      policy) == errSecSuccess
        else { throw Failure.identity }
    }

    static func check(_ path: URL, directory: Bool) throws {
        var info = stat()
        guard lstat(path.path, &info) == 0,
              path.resolvingSymlinksInPath().path == path.path,
              info.st_uid == getuid(), info.st_mode & 0o022 == 0,
              info.st_mode & S_IFMT == (directory ? S_IFDIR : S_IFREG),
              directory || (1...1_048_576).contains(info.st_size)
        else { throw Failure.source }
    }

    private func read(_ path: URL) throws -> Data {
        try Self.check(path, directory: false)
        return try Data(contentsOf: path)
    }

    func process() throws -> Process {
        let root = Self.checkout
        let build = root.appendingPathComponent("build")
        guard [build.appendingPathComponent("FRIDAY.app").path,
               build.appendingPathComponent("verification/FRIDAY.app").path].contains(bundle.path)
        else { throw Failure.identity }
        try Self.check(root, directory: true)
        try Self.check(build, directory: true)
        try Self.check(bundle, directory: true)
        try signature(bundle, requirement: #"identifier "local.ai-rd.friday""#)
        let resources = bundle.appendingPathComponent("Contents/Resources")
        let bootstrap = resources.appendingPathComponent("worker_bootstrap.py")
        let manifest = try JSONDecoder().decode(Manifest.self, from: read(resources.appendingPathComponent("worker.json")))
        guard manifest.identity == "friday.worker/v1", manifest.root == root.path,
              try read(bootstrap) == read(root.appendingPathComponent("scripts/worker_bootstrap.py")),
              manifest.files["src/friday/worker.py"] != nil, manifest.files["src/friday/ipc.py"] != nil,
              manifest.files[".venv/pyvenv.cfg"] != nil else { throw Failure.identity }
        var checked = Set<String>()
        for (relative, digest) in manifest.files {
            let path = root.appendingPathComponent(relative)
            guard (relative.hasPrefix("src/") || relative.hasPrefix(".venv/")),
                  !relative.split(separator: "/").contains("..") else { throw Failure.source }
            var parent = path.deletingLastPathComponent()
            while parent.path != root.path {
                guard parent.path.hasPrefix(root.path + "/") else { throw Failure.source }
                if !checked.insert(parent.path).inserted { break }
                try Self.check(parent, directory: true)
                parent.deleteLastPathComponent()
            }
            let actual = SHA256.hash(data: try read(path)).map { String(format: "%02x", $0) }.joined()
            guard actual == digest else { throw Failure.source }
        }
        let bin = root.appendingPathComponent(".venv/bin")
        try Self.check(bin, directory: true)
        let python = bin.appendingPathComponent("python")
        let base = URL(fileURLWithPath: "/Library/Frameworks/Python.framework/Versions/3.14")
        let target = base.appendingPathComponent("bin/python3.14").path
        guard try FileManager.default.destinationOfSymbolicLink(atPath: python.path) == "python3.14",
              try FileManager.default.destinationOfSymbolicLink(atPath: bin.appendingPathComponent("python3.14").path) == target,
              python.resolvingSymlinksInPath().path == target else { throw Failure.interpreter }
        try signature(URL(fileURLWithPath: target),
                      requirement: #"anchor apple generic and identifier "python3" and certificate leaf[subject.OU] = "BMM5U3QVKW""#)
        // The PSF launcher hands off to Python.app, which links the framework
        // library. Validate the host independently and pin the library bytes.
        try signature(base.appendingPathComponent("Resources/Python.app/Contents/MacOS/Python"),
                      requirement: #"anchor apple generic and identifier "org.python.python" and certificate leaf[subject.OU] = "BMM5U3QVKW""#)
        let library = try Data(contentsOf: base.appendingPathComponent("Python"), options: .mappedIfSafe)
        guard SHA256.hash(data: library).map({ String(format: "%02x", $0) }).joined() == manifest.runtime
        else { throw Failure.interpreter }

        let child = Process()
        child.executableURL = python
        child.arguments = ["-I", "-S", "-B", bootstrap.path]
        child.environment = ["PATH": "/usr/bin:/bin"]
        child.currentDirectoryURL = URL(fileURLWithPath: "/")
        child.standardError = FileHandle.nullDevice
        return child
    }
}
