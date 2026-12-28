import AppKit
import SwiftUI

struct AssistantView: View {
    let state: ShellState
    let stop: () -> Void
    let quit: () -> Void

    private var stopped: Bool { state.phase != .ready }

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            HStack(spacing: 12) {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable().frame(width: 62, height: 62).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text("FRIDAY").font(.system(size: 25, weight: .semibold)).tracking(1.4)
                    Text("On this Mac").foregroundStyle(.secondary)
                }
                Spacer()
                Text("14A.3").font(.system(.caption, design: .monospaced))
                    .foregroundStyle(.secondary)
            }

            VStack(alignment: .leading, spacing: 9) {
                row("Application", icon: "macwindow", value: state.phase.rawValue,
                    color: stopped ? .red : .primary)
                Divider()
                row("Python worker", icon: "cpu", value: state.workerStatus,
                    color: state.worker == .ready ? .green : .secondary)
            }
            .padding(16)
            .background(.background, in: RoundedRectangle(cornerRadius: 12))

            VStack(alignment: .leading, spacing: 10) {
                Label("Microphone", systemImage: "mic.slash")
                    .font(.headline)
                Group {
                    LabeledContent("macOS permission", value: state.permission.rawValue)
                    LabeledContent("FRIDAY input", value: state.inputStatus)
                    LabeledContent("Recording", value: state.recordingStatus)
                }
                .accessibilityElement(children: .contain)
            }
            .padding(16)
            .background(.background, in: RoundedRectangle(cornerRadius: 12))

            Text(statusDetail)
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, minHeight: 34, alignment: .leading)

            HStack {
                Button(role: .destructive, action: stop) {
                    Label("Emergency Stop", systemImage: "stop.fill")
                }
                .disabled(stopped)
                .keyboardShortcut(".", modifiers: .command)
                Spacer()
                Button("Quit FRIDAY", action: quit).keyboardShortcut("q")
            }
            .controlSize(.large)
        }
        .padding(.horizontal, 24)
        .padding(.bottom, 24)
        .padding(.top, 6)
        .frame(width: 454)
        .background(Color(nsColor: .windowBackgroundColor))
    }

    private var statusDetail: String {
        if stopped { return "FRIDAY is stopped. Quit and reopen the app to reset it." }
        switch state.worker {
        case .invalid: return "Worker validation failed. Check the local installation and rebuild from trusted source."
        case .unavailable: return "Worker recovery stopped. Check the installation before reopening FRIDAY."
        case .ready: return "The local worker is responding. Voice, chat and actions are unavailable."
        default: return "Checking the local worker. Voice, chat and actions are unavailable."
        }
    }

    private func row(_ label: String, icon: String, value: String, color: Color = .primary) -> some View {
        HStack {
            Label(label, systemImage: icon).foregroundStyle(.secondary)
            Spacer()
            Text(value).fontWeight(.medium).foregroundStyle(color)
        }
        .accessibilityElement(children: .combine)
    }
}
