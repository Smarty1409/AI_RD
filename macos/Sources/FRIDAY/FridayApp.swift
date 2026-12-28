import AppKit
import SwiftUI

@main
struct FridayApp {
    @MainActor
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        // A normal termination signal must follow the same cleanup path as Quit.
        signal(SIGTERM, SIG_IGN)
        let termination = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        termination.setEventHandler { app.terminate(nil) }
        termination.resume()
        withExtendedLifetime((delegate, termination)) { app.run() }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let state = ShellState(permission: .current())
    private(set) var statusItem: NSStatusItem?
    private(set) var window: NSWindow?
    private let phaseItem = NSMenuItem()
    private let workerItem = NSMenuItem()
    private let stopItem = NSMenuItem()
    private var supervisor: WorkerSupervisor?
    var workerPID: pid_t? { supervisor?.workerPID }
    private var workerGeneration = UUID()
    private var workerBundle = Bundle.main.bundleURL
    private var terminating = false

    override init() {
        super.init()
        state.onStop { [weak self] in
            guard let self, !self.terminating else { return }
            self.workerGeneration = UUID()
            self.supervisor?.stop(emergency: true)
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem = item
        item.menu = makeMenu()
        showAssistant()
        startWorker()
    }

    func startWorker(bundle: URL = Bundle.main.bundleURL) {
        guard supervisor == nil, state.phase == .ready else { return }
        workerBundle = bundle
        let generation = workerGeneration
        let worker = WorkerSupervisor(bundle: bundle) { [weak self] status, _ in
            DispatchQueue.main.async {
                guard let self, self.workerGeneration == generation, self.state.phase == .ready,
                      self.state.worker != status else { return }
                self.state.reportWorker(status)
                self.updateMenu()
                NSLog("FRIDAY worker · %@", status.rawValue)
            }
        }
        supervisor = worker
        worker.start()
    }

    func sendText() {
        guard let supervisor, let turn = state.beginTurn() else { return }
        let generation = workerGeneration
        supervisor.submit(turn.text, id: turn.id) { [weak self] result in
            DispatchQueue.main.async {
                guard let self, self.workerGeneration == generation else { return }
                self.state.finishTurn(turn.id, result: result)
                if case .proposal(let plan) = result {
                    Task { @MainActor [weak self] in
                        try? await Task.sleep(until: plan.deadline, clock: .continuous)
                        self?.decide(plan, approve: false)
                    }
                }
            }
        }
    }

    func decide(_ plan: ActionProposal, approve: Bool) {
        guard let supervisor, let id = state.beginDecision(plan, approve: approve) else { return }
        let generation = workerGeneration
        supervisor.decide(plan, approve: approve) { [weak self] result in
            DispatchQueue.main.async {
                guard let self, self.workerGeneration == generation else { return }
                self.state.finishTurn(id, result: result)
            }
        }
    }

    func resetConversation() {
        guard let supervisor, state.phase == .ready, state.worker == .ready else { return }
        if let plan = state.executing {
            state.requestCancel()
            supervisor.cancel(plan)
            return
        }
        // v1 task.cancel is for approved tasks only. Invalidate locally first,
        // then replace the whole session rather than racing a blocked read.
        let interrupted = state.pending != nil
        let generation = UUID()
        workerGeneration = generation
        state.resetChat()
        updateMenu()
        supervisor.stop(emergency: interrupted) { [weak self] _ in
            DispatchQueue.main.async {
                guard let self, self.workerGeneration == generation, self.state.phase == .ready else { return }
                guard self.workerPID == nil else {
                    self.state.reportWorker(.unavailable)
                    self.updateMenu()
                    return
                }
                self.supervisor = nil
                self.startWorker(bundle: self.workerBundle)
            }
        }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let supervisor else { return .terminateNow }
        guard !terminating else { return .terminateLater }
        terminating = true
        state.prepareToQuit()
        supervisor.stop(emergency: false) { clean in
            // terminateLater runs a nested AppKit event loop. Quit can itself
            // originate on the main dispatch queue, so do not queue behind it.
            RunLoop.main.perform(inModes: [.common, .default, .modalPanel]) {
                MainActor.assumeIsolated {
                    NSLog("FRIDAY worker · %@", clean ? "Clean shutdown" : "Unclean shutdown")
                    NSApp.reply(toApplicationShouldTerminate: true)
                }
            }
        }
        return .terminateLater
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showAssistant()
        return true
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        state.permission = .current()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    func applicationWillTerminate(_ notification: Notification) {
        shutDown()
    }

    func makeMenu() -> NSMenu {
        let menu = NSMenu(title: "FRIDAY")
        menu.autoenablesItems = false
        phaseItem.isEnabled = false
        menu.addItem(phaseItem)
        workerItem.isEnabled = false
        menu.addItem(workerItem)
        menu.addItem(.separator())
        let show = menu.addItem(withTitle: "Show FRIDAY", action: #selector(showAssistant), keyEquivalent: "")
        show.target = self
        stopItem.title = "Emergency Stop"
        stopItem.target = self
        stopItem.action = #selector(stop)
        stopItem.keyEquivalent = "."
        menu.addItem(stopItem)
        menu.addItem(.separator())
        let quit = menu.addItem(withTitle: "Quit FRIDAY", action: #selector(quitApp), keyEquivalent: "q")
        quit.target = self
        state.onStop { [weak self] in self?.updateMenu() }
        updateMenu()
        return menu
    }

    private func updateMenu() {
        let stopped = state.phase != .ready
        phaseItem.title = "Application · " + state.phase.rawValue
        workerItem.title = "Worker · " + state.workerStatus
        stopItem.isEnabled = !stopped
        statusItem?.button?.title = stopped ? "FRIDAY · Stopped" : "FRIDAY"
        statusItem?.button?.toolTip = "FRIDAY · " + state.phase.rawValue + " · " + state.recordingStatus
    }

    func assistantWindow() -> NSWindow? {
        guard state.phase != .quitting else { return nil }
        if let window { return window }
        let view = AssistantView(state: state, send: { [weak self] in self?.sendText() },
                                 reset: { [weak self] in self?.resetConversation() },
                                 decide: { [weak self] plan, approve in self?.decide(plan, approve: approve) },
                                 stop: { [weak self] in self?.stop() },
                                 quit: { [weak self] in self?.quitApp() })
        let controller = NSHostingController(rootView: view)
        let panel = NSWindow(contentViewController: controller)
        panel.title = "FRIDAY"
        panel.styleMask = [.titled, .closable, .miniaturizable]
        panel.isReleasedWhenClosed = false
        panel.setContentSize(controller.view.fittingSize)
        panel.center()
        window = panel
        return panel
    }

    @objc func showAssistant() {
        guard let panel = assistantWindow() else { return }
        state.permission = .current()
        NSApp.activate()
        if panel.isMiniaturized { panel.deminiaturize(nil) }
        panel.makeKeyAndOrderFront(nil)
    }

    @objc func stop() {
        state.emergencyStop()
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }

    func shutDown() {
        state.prepareToQuit()
        supervisor = nil
        if let statusItem {
            NSStatusBar.system.removeStatusItem(statusItem)
            self.statusItem = nil
        }
        window?.orderOut(nil)
        window = nil
    }
}
