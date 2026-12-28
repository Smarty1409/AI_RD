import AppKit
import AVFoundation
import Testing
@testable import FRIDAY

@Suite("Native shell", .serialized)
@MainActor
struct ShellTests {
    @Test("macOS authorization alone never implies enabled input or recording")
    func permissionStates() {
        let examples: [(AVAuthorizationStatus, MicrophonePermission)] = [
            (.authorized, .authorized), (.denied, .denied),
            (.notDetermined, .undetermined), (.restricted, .restricted),
        ]
        let state = ShellState(permission: .unknown)
        for (osStatus, expected) in examples {
            state.permission = MicrophonePermission(osStatus)
            #expect(state.permission == expected)
            #expect(state.inputStatus == "Disabled")
            #expect(state.recordingStatus == "Not recording")
        }
    }

    @Test("Startup is local and disconnected")
    func startup() {
        let state = ShellState(permission: .undetermined)
        #expect(state.phase == .ready)
        #expect(state.workerStatus == "Not connected")
    }

    @Test("Stop latches before synchronous cleanup, even when called twice")
    func stop() {
        let state = ShellState(permission: .authorized)
        var cleanup: [String] = []
        state.onStop {
            #expect(state.phase == .stopped)
            state.emergencyStop()
            cleanup.append("first")
        }
        state.onStop { cleanup.append("second") }
        state.emergencyStop()
        #expect(cleanup == ["first", "second"])
        state.emergencyStop()
        state.onStop { cleanup.append("late") }
        state.prepareToQuit()
        #expect(cleanup == ["first", "second", "late"])
        #expect(state.phase == .quitting)
    }

    @Test("Quit also runs stop handlers and cannot be reversed")
    func quit() {
        let state = ShellState(permission: .denied)
        var count = 0
        state.onStop { count += 1 }
        state.prepareToQuit()
        state.prepareToQuit()
        state.emergencyStop()
        #expect(count == 1)
        #expect(state.phase == .quitting)
    }

    @Test("Menu actions target the native delegate and reflect a latched stop")
    func menu() throws {
        _ = NSApplication.shared
        let delegate = AppDelegate()
        let menu = delegate.makeMenu()
        let show = try #require(menu.item(withTitle: "Show FRIDAY"))
        let stop = try #require(menu.item(withTitle: "Emergency Stop"))
        let quit = try #require(menu.item(withTitle: "Quit FRIDAY"))
        #expect(show.target === delegate)
        #expect(show.action == #selector(AppDelegate.showAssistant))
        #expect(stop.target === delegate)
        #expect(stop.action == #selector(AppDelegate.stop))
        #expect(quit.target === delegate)
        #expect(quit.keyEquivalent == "q")
        #expect(menu.item(withTitle: "Worker · Not connected") != nil)
        #expect(stop.isEnabled)
        delegate.stop()
        #expect(!stop.isEnabled)
        #expect(menu.item(withTitle: "Application · Emergency stop active") != nil)
        #expect(quit.isEnabled)
    }

    @Test("Window fits its contents, survives close and releases on termination")
    func windowLifecycle() throws {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        let window = try #require(delegate.assistantWindow())
        let view = try #require(window.contentView)
        #expect(window.title == "FRIDAY")
        #expect(view.fittingSize.width > 0)
        #expect(view.fittingSize.height > 0)
        #expect(view.bounds.width >= view.fittingSize.width)
        #expect(view.bounds.height >= view.fittingSize.height)
        #expect(!delegate.applicationShouldTerminateAfterLastWindowClosed(app))
        window.close()
        #expect(delegate.assistantWindow() === window)
        delegate.stop()
        #expect(delegate.assistantWindow() === window)
        #expect(delegate.state.phase == .stopped)
        delegate.applicationWillTerminate(Notification(name: NSApplication.willTerminateNotification))
        #expect(delegate.state.phase == .quitting)
        #expect(delegate.window == nil)
        #expect(delegate.assistantWindow() == nil)
    }
}
