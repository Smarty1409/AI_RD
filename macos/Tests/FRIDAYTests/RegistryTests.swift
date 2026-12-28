import AppKit
import Testing
@testable import FRIDAY

@Suite("Installed application identity")
struct RegistryTests {
    @Test("Queries preserve editions and technical names, never commands or paths")
    func queries() {
        for (request, expected) in [
            ("FRIDAY, open WhatsApp.", "WhatsApp"), ("open my browser", "my browser"),
            ("Start Discord Canary!", "Discord Canary"), ("Launch the TextEdit app", "TextEdit"),
            ("Hey FRIDAY please open VS Code", "VS Code"), ("Open Editor ID 123456789abc", "Editor ID 123456789abc")
        ] {
            #expect(AppRegistry.query(request) == expected)
        }
        #expect(AppRegistry.key("\u{200e}WhatsApp") == AppRegistry.key("whats app"))
        #expect(AppRegistry.key("VS-Code") == AppRegistry.key("vs code"))
        #expect(AppRegistry.key("Discord Canary") != AppRegistry.key("Discord"))
        #expect(AppRegistry.key("Editor 2") != AppRegistry.key("Editor"))
        for text in ["yes", "please approve", "Open ../Foo.app", "Open file:///tmp", "Open -a Foo",
                     "Open $(pwd)", "Launch Foo and Bar", "Open Foo then launch Bar", "open it",
                     "Open A\u{202e}pp", "Launch foo\nbar", "Open Calculator;date", "Open " + String(repeating: "a", count: 101)] {
            #expect(AppRegistry.query(text) == nil)
        }
    }

    @Test("Duplicate names always require a unique current selector")
    func duplicates() {
        func copy(_ prefix: String, _ path: String) -> InstalledApp {
            InstalledApp(url: URL(fileURLWithPath: path), identifier: "example.Editor",
                         signer: "TEST", codeHashes: [], version: "1", token: String(repeating: prefix, count: 64))
        }
        let first = copy("a", "/Applications/Editor.app")
        let second = copy("b", "/Other/Editor.app")
        let both = [first, second]
        #expect(AppRegistry.select(both, hint: nil) == .ambiguous(both))
        #expect(AppRegistry.select(both, hint: second.hint) == .found(second))
        #expect(AppRegistry.select([first], hint: second.hint) == .changed)
        #expect(AppRegistry.select([first, first], hint: first.hint) == .ambiguous([first, first]))
        #expect(AppRegistry.select([], hint: nil) == .missing)
    }

    @Test("Refresh sees installs, moves and removals while ignoring aliases, packages and unsafe nodes")
    func discovery() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString)
        func create(_ path: String) throws -> URL {
            let url = root.appendingPathComponent(path, isDirectory: true)
            try fm.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            return url
        }
        let folder = try create("Developer")
        defer { try? fm.removeItem(at: root) }
        #expect(AppRegistry.bundles(in: [root]).isEmpty)
        let app = try create("Developer/Editor.app")
        _ = try create("Developer/Editor.app/Contents/Helper.app")
        _ = try create(".Private/Hidden.app")
        _ = try create("a/b/c/d/e/TooDeep.app")
        let unsafe = try create("Untrusted.app")
        try fm.setAttributes([.posixPermissions: 0o777], ofItemAtPath: unsafe.path)
        try fm.createSymbolicLink(at: root.appendingPathComponent("Alias.app"), withDestinationURL: app)
        #expect(AppRegistry.bundles(in: [root, folder]).map(\.lastPathComponent) == ["Editor.app"])
        let moved = root.appendingPathComponent("Moved.app")
        try fm.moveItem(at: app, to: moved)
        #expect(AppRegistry.bundles(in: [root]).map(\.lastPathComponent) == ["Moved.app"])
        try fm.removeItem(at: moved)
        #expect(AppRegistry.bundles(in: [root]).isEmpty)
    }

    @Test("An unsigned lookalike, relabeled bundle and symlinked executable confer no authority")
    func untrusted() throws {
        let fm = FileManager.default
        let base = fm.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent(UUID().uuidString)
        let app = base.appendingPathComponent("WhatsApp.app")
        let bin = app.appendingPathComponent("Contents/MacOS")
        let file = bin.appendingPathComponent("Editor")
        try fm.createDirectory(at: bin, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: base) }
        let plist = ["CFBundlePackageType": "APPL", "CFBundleIdentifier": "example.Editor",
                     "CFBundleName": "Editor", "CFBundleExecutable": "Editor"]
        try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
            .write(to: app.appendingPathComponent("Contents/Info.plist"))
        try Data("invalid".utf8).write(to: file)
        try fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: file.path)
        let entry = try #require(AppRegistry.metadata(app))
        #expect(!entry.names.contains("whatsapp"))
        #expect(AppRegistry.verify(entry) == nil)
        try fm.removeItem(at: file)
        try fm.createSymbolicLink(at: file, withDestinationURL: URL(fileURLWithPath: "/usr/bin/true"))
        #expect(AppRegistry.metadata(app) == nil)
    }

    @Test("The signed helper can reply before the worker closes the dispatch pipe")
    func openPipe() throws {
        guard case .found(let app) = AppRegistry.resolve("Calculator") else {
            Issue.record("Calculator unavailable")
            return
        }
        let process = Process()
        let input = Pipe(), output = Pipe()
        process.executableURL = WorkerLaunch.checkout.appendingPathComponent(
            "build/verification/FRIDAY.app/Contents/Helpers/FridayLaunch")
        process.standardInput = input
        process.standardOutput = output
        try process.run()
        defer {
            try? input.fileHandleForWriting.close()
            process.waitUntilExit()
        }
        try input.fileHandleForWriting.write(contentsOf: Data("app.lookup\nCalculator\n".utf8))
        var fd = pollfd(fd: output.fileHandleForReading.fileDescriptor, events: Int16(POLLIN), revents: 0)
        try #require(poll(&fd, 1, 4000) == 1)
        let data = try output.fileHandleForReading.readToEnd()
        #expect(data == Data((app.token + "\n").utf8))
    }

    @Test("The real registry binds aliases, paths and a live signed identity without launching")
    func appleApp() throws {
        guard case .found(let app) = AppRegistry.resolve("Text Edit") else {
            Issue.record("Expected an installed, signed TextEdit")
            return
        }
        #expect(app.identifier == "com.apple.TextEdit")
        #expect(!app.codeHashes.isEmpty)
        #expect(AppRegistry.fingerprint(url: app.url, identifier: app.identifier, signer: app.signer,
                                        hashes: app.codeHashes.union([Data([1])]), version: app.version) != app.token)
        #expect(app.stillInstalled())
        #expect(AppRegistry.resolve("TextEdit ID " + app.hint) == .found(app))
        #expect(AppRegistry.resolve("TextEdit ID 000000000000") == .changed)
        #expect(AppRegistry.resolve("MissingFRIDAYApp123456") == .missing)
        #expect(AppRegistry.resolve("/Applications/TextEdit.app") == .unsafe)
        if case .found(let browser) = AppRegistry.resolve("my browser") {
            let handler = NSWorkspace.shared.urlForApplication(toOpen: URL(string: "https://example.invalid/")!)
            #expect(browser.url.path == handler?.resolvingSymlinksInPath().path)
        }
    }
}
