import AppKit
import Security

/// One fixed operation per process. No paths, options or scripts from the user.
@main
struct FridayLaunch {
    // Require a PSF interpreter directly supervised by this copy of FRIDAY.
    // A shell piping strings into a standalone helper must not dispatch.
    private static func validParent(_ pid: pid_t) -> Bool {
        var info = kinfo_proc()
        var length = MemoryLayout<kinfo_proc>.stride
        var mib: [Int32] = [CTL_KERN, KERN_PROC, KERN_PROC_PID, pid]
        guard sysctl(&mib, 4, &info, &length, nil, 0) == 0, length > 0,
              let app = NSRunningApplication(processIdentifier: info.kp_eproc.e_ppid),
              app.bundleIdentifier == "local.ai-rd.friday", let bundle = app.bundleURL,
              bundle.appendingPathComponent("Contents/Helpers/FridayLaunch").path == CommandLine.arguments[0],
              trusted(bundle, #"identifier "local.ai-rd.friday""#) else { return false }
        var guest: SecCode?
        var policy: SecRequirement?
        let attributes = [kSecGuestAttributePid as String: NSNumber(value: pid)]
        let rule = #"anchor apple generic and identifier "org.python.python" and certificate leaf[subject.OU] = "BMM5U3QVKW""#
        guard SecCodeCopyGuestWithAttributes(nil, attributes as CFDictionary, [], &guest) == errSecSuccess,
              let guest, SecRequirementCreateWithString(rule as CFString, [], &policy) == errSecSuccess,
              let policy else { return false }
        return SecCodeCheckValidity(guest, [], policy) == errSecSuccess
    }

    private static func trusted(_ app: URL, _ requirement: String) -> Bool {
        var code: SecStaticCode?
        var policy: SecRequirement?
        guard SecStaticCodeCreateWithPath(app as CFURL, [], &code) == errSecSuccess, let code,
              SecRequirementCreateWithString(requirement as CFString, [], &policy) == errSecSuccess,
              let policy else { return false }
        return SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSStrictValidate), policy) == errSecSuccess
    }

    @MainActor static func main() async {
        let parent = getppid()
        var info = stat()
        guard CommandLine.arguments.count == 1, parent > 1, getuid() != 0, geteuid() == getuid(),
              fstat(STDIN_FILENO, &info) == 0, info.st_mode & S_IFMT == S_IFIFO else { exit(2) }
        // The worker writes one atomic packet below PIPE_BUF. A buffered
        // read waiting for EOF would deadlock the subsequent dispatch gate.
        var bytes = [UInt8](repeating: 0, count: 512)
        let count = bytes.withUnsafeMutableBytes { Darwin.read(STDIN_FILENO, $0.baseAddress, $0.count) }
        guard (1..<512).contains(count),
              let input = String(bytes: bytes.prefix(count), encoding: .utf8), input.hasSuffix("\n")
        else { exit(2) }
        let parts = input.dropLast().components(separatedBy: "\n")
        if parts.count == 2, parts[0] == "app.lookup" {
            switch AppRegistry.resolve(parts[1]) {
            case .found(let app): print(app.token)
            case .missing: print("missing")
            case .ambiguous(let apps):
                let options = apps.prefix(3).map { app in
                    return "\(app.url.path) (\(app.identifier)) • ID \(app.hint)"
                }
                let message = "Which copy? Send Open \(parts[1]) ID followed by the code. " +
                    options.joined(separator: " or ")
                print(message.unicodeScalars.count <= 385 ? "choices " + message :
                    "choices Multiple verified copies match. Use a more specific installed name.")
            case .changed, .unsafe: print("unverified")
            }
            return
        }
        guard parts.count >= 2, parts.count == (parts[0] == "app.open" ? 3 : 2),
              let target = ActionTarget(operation: parts[0], target: parts[1])
        else { exit(2) }
        guard validParent(parent) else { exit(3) }
        let workspace = NSWorkspace.shared
        let config = NSWorkspace.OpenConfiguration()
        config.activates = true
        config.createsNewApplicationInstance = false
        let path: URL
        let identifier: String
        let launched: NSRunningApplication
        var expected: InstalledApp?
        do {
            switch target {
            case .application(let name):
                guard case .found(let app) = AppRegistry.resolve(name),
                      app.token == parts[2], getppid() == parent else { exit(3) }
                path = app.url
                identifier = app.identifier
                expected = app
                // Launch Services can otherwise reuse another installed copy.
                guard NSRunningApplication.runningApplications(withBundleIdentifier: identifier)
                    .allSatisfy({ app.matchesRunning($0) }) else { exit(3) }
                // Return the independently recomputed identity. EOF, timeout or
                // a dead worker must never turn verification into a launch.
                try FileHandle.standardOutput.write(contentsOf: Data((app.token + "\n").utf8))
                var descriptor = pollfd(fd: STDIN_FILENO, events: Int16(POLLIN), revents: 0)
                guard poll(&descriptor, 1, 2000) == 1,
                      try FileHandle.standardInput.read(upToCount: 1) == Data([49]),
                      getppid() == parent, app.stillInstalled() else { exit(3) }
                launched = try await workspace.openApplication(at: path, configuration: config)
            case .website(let address):
                // Resolve the system HTTPS handler independently of any site-specific universal link.
                guard let url = URL(string: address),
                      let handler = workspace.urlForApplication(toOpen: URL(string: "https://example.invalid/")!),
                      let id = Bundle(url: handler)?.bundleIdentifier,
                      trusted(handler, "anchor apple generic"), getppid() == parent else { exit(3) }
                path = handler
                identifier = id
                launched = try await workspace.open([url], withApplicationAt: path, configuration: config)
            case .workspace:
                // Attest the caller only. Only Stage 9 may dispatch a workspace.
                print("parent-verified")
                return
            }

            for _ in 0..<80 {
                guard getppid() == parent, !launched.isTerminated else { exit(4) }
                if workspace.runningApplications.contains(where: {
                    $0.processIdentifier == launched.processIdentifier && $0.bundleIdentifier == identifier &&
                    $0.bundleURL?.resolvingSymlinksInPath().path == path.resolvingSymlinksInPath().path &&
                    $0.isFinishedLaunching && !$0.isTerminated && (expected?.matchesRunning($0) ?? true)
                }) {
                    print("verified")
                    return
                }
                try await Task.sleep(for: .milliseconds(100))
            }
        } catch { exit(4) }
        exit(4)
    }
}
