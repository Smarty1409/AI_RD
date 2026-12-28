import AppKit
import CryptoKit
import Darwin
import Security

/// A fresh, bounded snapshot for each request. No user-supplied file paths,
/// execution, Launch Services registration or recursive search of the home folder.
struct InstalledApp: Equatable, Sendable {
    let url: URL
    let identifier: String
    let signer: String
    let codeHashes: Set<Data>
    let version: String
    let token: String
    var name: String { url.deletingPathExtension().lastPathComponent }
    var hint: String { String(token.prefix(12)) }
    var details: String { "\(url.path)\n\(identifier) · \(signer)" }

    func stillInstalled() -> Bool {
        AppRegistry.fingerprint(url: url, identifier: identifier, signer: signer,
                                hashes: codeHashes, version: version) == token
    }

    func matchesRunning(_ app: NSRunningApplication) -> Bool {
        guard !app.isTerminated, app.bundleIdentifier == identifier,
              app.bundleURL?.resolvingSymlinksInPath().path == url.path else { return false }
        let attrs = [kSecGuestAttributePid as String: NSNumber(value: app.processIdentifier)]
        var code: SecCode?
        var running: SecStaticCode?
        var info: CFDictionary?
        guard SecCodeCopyGuestWithAttributes(nil, attrs as CFDictionary, [], &code) == errSecSuccess,
              let code, SecCodeCheckValidity(code, [], nil) == errSecSuccess,
              SecCodeCopyStaticCode(code, [], &running) == errSecSuccess, let running,
              SecCodeCopySigningInformation(running, [], &info) == errSecSuccess,
              let values = info as? [String: Any] else { return false }
        guard let liveHash = values[kSecCodeInfoUnique as String] as? Data else { return false }
        return codeHashes.contains(liveHash)
    }
}

enum Resolution: Equatable {
    case found(InstalledApp), ambiguous([InstalledApp]), missing, unsafe, changed
}

enum AppRegistry {
    static var roots: [URL] {
        var locations = ["/Applications", "/System/Applications",
                         "/System/Library/CoreServices/Applications",
                         "/System/Cryptexes/App/System/Applications",
                         "/System/Volumes/Preboot/Cryptexes/App/System/Applications"]
        if let home = getpwuid(getuid())?.pointee.pw_dir {
            locations.append(String(cString: home) + "/Applications")
        }
        return locations.map { URL(fileURLWithPath: $0, isDirectory: true) }
    }

    static func key(_ value: String) -> String {
        // Do not strip non-Latin letters, version numbers or edition names.
        let normalized = value.precomposedStringWithCanonicalMapping
            .folding(options: [.caseInsensitive, .widthInsensitive], locale: Locale(identifier: "en_US_POSIX"))
        return String(normalized.unicodeScalars.filter { !" ._-".unicodeScalars.contains($0) && $0.value != 0x200e })
    }

    static func safeName(_ name: String) -> Bool {
        guard (1...100).contains(name.unicodeScalars.count), name.utf8.count <= 300,
              !name.contains(".."), !name.hasPrefix("-"), !name.hasPrefix(" "), !name.hasSuffix(" "),
              name.rangeOfCharacter(from: .alphanumerics) != nil else { return false }
        return name.unicodeScalars.allSatisfy {
            CharacterSet.alphanumerics.contains($0) || " ._+-()'".unicodeScalars.contains($0)
        }
    }

    static func query(_ text: String) -> String? {
        guard let match = text.wholeMatch(of: /(?i)(?:(?:hey )?friday,? +)?(?:please +)?(?:open|launch|start) +(?:the +)?(.+?)(?: +app)?[.!]?/) else { return nil }
        let name = String(match.1)
        guard safeName(name), name.firstMatch(of: /(?i)\b(?:then|and|or|project|workspace|workflow|it|ai_rd)\b/) == nil,
              name.lowercased() != "ai rd" else { return nil }
        return name
    }

    private static func trustedNode(_ url: URL, kind: mode_t) -> stat? {
        var info = stat()
        guard lstat(url.path, &info) == 0, info.st_mode & S_IFMT == kind,
              info.st_uid == 0 || info.st_uid == getuid(), info.st_mode & 0o002 == 0,
              info.st_mode & 0o020 == 0 || info.st_gid == 80 || info.st_gid == 0 else { return nil }
        return info
    }

    static func bundles(in roots: [URL] = roots) -> [URL] {
        var seen = Set<String>()
        var result = [URL]()
        var remaining = 12_000
        func visit(_ folder: URL, _ depth: Int) {
            guard depth <= 4, remaining > 0, let node = trustedNode(folder, kind: S_IFDIR),
                  seen.insert("\(node.st_dev)/\(node.st_ino)").inserted,
                  let items = try? FileManager.default.contentsOfDirectory(
                    at: folder, includingPropertiesForKeys: [.isPackageKey], options: [.skipsHiddenFiles])
            else { return }
            for item in items.sorted(by: { $0.path < $1.path }) {
                guard remaining > 0 else { break }
                remaining -= 1
                guard trustedNode(item, kind: S_IFDIR) != nil,
                      item.lastPathComponent.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) })
                else { continue }
                if item.pathExtension.lowercased() == "app" {
                    result.append(item)
                } else if (try? item.resourceValues(forKeys: [.isPackageKey]).isPackage) == false {
                    visit(item, depth + 1)
                }
            }
        }
        for root in roots {
            let canonical = root.resolvingSymlinksInPath()
            // The OS may mount its own applications via a sealed cryptex.
            guard canonical.path == root.path || (root.path.hasPrefix("/System/Cryptexes/") &&
                canonical.path.hasPrefix("/System/Volumes/Preboot/Cryptexes/")) else { continue }
            visit(canonical, 0)
        }
        return result
    }

    struct Entry {
        let url: URL
        let identifier: String
        let names: Set<String>
        let version: String
    }

    static func metadata(_ url: URL) -> Entry? {
        let contents = url.appendingPathComponent("Contents")
        let file = contents.appendingPathComponent("Info.plist")
        guard trustedNode(url, kind: S_IFDIR) != nil, trustedNode(contents, kind: S_IFDIR) != nil,
              let info = trustedNode(file, kind: S_IFREG), (1...4_194_304).contains(info.st_size),
              let data = try? Data(contentsOf: file),
              let plist = try? PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any],
              plist["CFBundlePackageType"] as? String == "APPL",
              (plist["LSBackgroundOnly"] as? Bool) != true,
              let identifier = plist["CFBundleIdentifier"] as? String,
              identifier.wholeMatch(of: /[A-Za-z0-9][A-Za-z0-9_.-]{0,199}/) != nil,
              identifier != "local.ai-rd.friday",
              let executable = plist["CFBundleExecutable"] as? String, !executable.isEmpty,
              !executable.contains("/"), !executable.hasPrefix(".") else { return nil }
        let macOS = contents.appendingPathComponent("MacOS")
        let binary = macOS.appendingPathComponent(executable)
        guard trustedNode(macOS, kind: S_IFDIR) != nil, trustedNode(binary, kind: S_IFREG) != nil,
              access(binary.path, X_OK) == 0 else { return nil }
        // A rename alone must never confer the name of a different product.
        var names = Set<String>()
        for field in ["CFBundleDisplayName", "CFBundleName"] {
            if let value = plist[field] as? String, !key(value).isEmpty { names.insert(key(value)) }
        }
        let filename = key(url.deletingPathExtension().lastPathComponent)
        if filename == key(executable) || names.contains(filename + "launcher") { names.insert(filename) }
        // Aliases add vocabulary only. They never supply a launch path.
        if identifier == "com.microsoft.VSCode" {
            names.formUnion(["vscode", "visualstudiocode"])
        }
        guard !names.isEmpty else { return nil }
        return Entry(url: url, identifier: identifier, names: names, version: plist["CFBundleVersion"] as? String ?? "")
    }

    static func fingerprint(url: URL, identifier: String, signer: String, hashes: Set<Data>, version: String) -> String? {
        guard let node = trustedNode(url, kind: S_IFDIR), url.path == url.resolvingSymlinksInPath().path
        else { return nil }
        let fields = [url.path, identifier, signer, hashes.map { $0.base64EncodedString() }.sorted().joined(separator: ","), version,
                      String(node.st_dev), String(node.st_ino)]
        return SHA256.hash(data: Data(fields.joined(separator: "\0").utf8))
            .map { String(format: "%02x", $0) }.joined()
    }

    static func verify(_ entry: Entry) -> InstalledApp? {
        var code: SecStaticCode?
        var policy: SecRequirement?
        var info: CFDictionary?
        let url = entry.url
        guard let before = trustedNode(url, kind: S_IFDIR),
              url.path == url.resolvingSymlinksInPath().path,
              SecStaticCodeCreateWithPath(url as CFURL, [], &code) == errSecSuccess, let code,
              SecRequirementCreateWithString("anchor apple generic" as CFString, [], &policy) == errSecSuccess,
              let policy, SecStaticCodeCheckValidity(code, SecCSFlags(
                rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures), policy) == errSecSuccess,
              SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let values = info as? [String: Any],
              values[kSecCodeInfoIdentifier as String] as? String == entry.identifier,
              let hash = values[kSecCodeInfoUnique as String] as? Data, !hash.isEmpty,
              let after = trustedNode(url, kind: S_IFDIR), before.st_dev == after.st_dev,
              before.st_ino == after.st_ino, let current = metadata(url),
              current.identifier == entry.identifier, current.names == entry.names, current.version == entry.version
        else { return nil }
        let signer = values[kSecCodeInfoTeamIdentifier as String] as? String ?? "Apple trust chain"
        // macOS can inspect arm64e.x1 by default while launching arm64e on
        // this M2. Bind every supported slice of the verified universal app.
        var hashes: Set<Data> = [hash]
        for arch in ["arm64", "arm64e", "arm64e.x1", "arm64.x1", "x86_64", "x86_64h"] {
            var slice: SecStaticCode?
            var details: CFDictionary?
            let attrs = [kSecCodeAttributeArchitecture as String: arch] as CFDictionary
            guard SecStaticCodeCreateWithPathAndAttributes(url as CFURL, [], attrs, &slice) == errSecSuccess,
                  let slice else { continue }
            guard SecCodeCopySigningInformation(slice, SecCSFlags(rawValue: kSecCSSigningInformation), &details) == errSecSuccess,
                  let fields = details as? [String: Any],
                  fields[kSecCodeInfoIdentifier as String] as? String == entry.identifier,
                  (fields[kSecCodeInfoTeamIdentifier as String] as? String ?? "Apple trust chain") == signer,
                  let digest = fields[kSecCodeInfoUnique as String] as? Data, !digest.isEmpty
            else { return nil }
            hashes.insert(digest)
        }
        guard entry.identifier != "com.microsoft.VSCode" || signer == "UBF8T346G9",
              let token = fingerprint(url: url, identifier: entry.identifier, signer: signer,
                                      hashes: hashes, version: entry.version),
              let final = trustedNode(url, kind: S_IFDIR),
              final.st_dev == before.st_dev, final.st_ino == before.st_ino else { return nil }
        return InstalledApp(url: url, identifier: entry.identifier, signer: signer,
                            codeHashes: hashes, version: entry.version, token: token)
    }

    static func select(_ matches: [InstalledApp], hint: String?) -> Resolution {
        let filtered = matches.filter { hint == nil || $0.hint == hint }
        if filtered.count == 1 { return .found(filtered[0]) }
        if filtered.isEmpty { return hint == nil ? .missing : .changed }
        return .ambiguous(filtered)
    }

    static func resolve(_ query: String) -> Resolution {
        guard safeName(query) else { return .unsafe }
        let selector = query.wholeMatch(of: /(.+) ID ([a-f0-9]{12})/)
        let name = key(selector.map { String($0.1) } ?? query)
        let hint = selector.map { String($0.2) }
        let browser = ["mybrowser", "defaultbrowser", "mydefaultbrowser"].contains(name)
        let handler = browser ? NSWorkspace.shared.urlForApplication(
            toOpen: URL(string: "https://example.invalid/")!)?.resolvingSymlinksInPath() : nil
        let possible = bundles().compactMap(metadata).filter {
            browser ? $0.url.path == handler?.path : $0.names.contains(name)
        }
        guard !possible.isEmpty else { return .missing }
        let verified = possible.compactMap(verify)
        guard verified.count == possible.count else { return .unsafe }
        return select(verified, hint: hint)
    }
}
