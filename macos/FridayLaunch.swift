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
              fstat(STDIN_FILENO, &info) == 0, info.st_mode & S_IFMT == S_IFIFO,
              let data = try? FileHandle.standardInput.read(upToCount: 256),
              let input = String(data: data, encoding: .utf8), input.hasSuffix("\n") else { exit(2) }
        let parts = input.dropLast().components(separatedBy: "\n")
        guard parts.count == 2, let target = ActionTarget(operation: parts[0], target: parts[1])
        else { exit(2) }
        guard validParent(parent) else { exit(3) }
        let workspace = NSWorkspace.shared
        let config = NSWorkspace.OpenConfiguration()
        config.activates = true
        config.createsNewApplicationInstance = false
        let path: URL
        let identifier: String
        let launched: NSRunningApplication
        do {
            switch target {
            case .application(let name):
                path = URL(fileURLWithPath: "/System/Applications/\(name).app")
                identifier = name == "Calculator" ? "com.apple.calculator" : "com.apple.TextEdit"
                guard trusted(path, "anchor apple and identifier \"\(identifier)\""),
                      getppid() == parent else { exit(3) }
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
                    $0.isFinishedLaunching && !$0.isTerminated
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
