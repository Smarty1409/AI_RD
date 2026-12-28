import AppKit
import SwiftUI

struct AssistantView: View {
    @Bindable var state: ShellState
    let voice: VoiceInput
    let send: () -> Void
    let reset: () -> Void
    let decide: (ActionProposal, Bool) -> Void
    let stop: () -> Void
    let quit: () -> Void
    @FocusState private var editing: Bool

    private var stopped: Bool { state.phase != .ready }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 10) {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable().frame(width: 54, height: 54).accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text("FRIDAY").font(.title.bold()).tracking(1.2)
                    Text("Local voice · Approval required").foregroundStyle(.secondary)
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 5) {
                    Text("Application · " + state.phase.rawValue)
                    HStack(spacing: 6) {
                        Circle().fill(state.worker == .ready ? Color.green : Color.secondary)
                            .frame(width: 7, height: 7)
                        Text("Python worker · " + state.workerStatus)
                    }
                }
                .font(.callout)
            }
            Divider()
            HStack {
                Label("Conversation", systemImage: "bubble.left.and.bubble.right").font(.headline)
                Spacer()
                Button("New chat", systemImage: "square.and.pencil", action: reset)
                    .disabled(!state.canSend)
                    .help("Clear this transcript and start a fresh worker session")
            }

            if let proposal = state.proposal {
                approvalCard(proposal)
            } else {
                transcript
            }
            composer
            Text(statusDetail)
                .font(.callout).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, minHeight: 34, alignment: .topLeading)

            HStack(spacing: 16) {
                Image(systemName: state.mic == .recording ? "mic.fill" : "mic.slash")
                    .foregroundStyle(state.mic == .recording ? Color.red : Color.secondary)
                    .accessibilityLabel("Microphone")
                microphone("macOS permission", state.permission.rawValue)
                Spacer()
                microphone("FRIDAY input", state.inputStatus)
                Spacer()
                microphone("Recording", state.recordingStatus)
                Spacer()
                if state.mic == .off {
                    Button(state.permission == .undetermined ? "Allow mic…" : "Talk · 7s") { voice.begin() }
                        .disabled(!state.canSend || !state.draft.isEmpty)
                        .help("One local English command. No audio stored. Each launch still needs your click.")
                } else {
                    Button("Cancel") { voice.cancel("Voice input canceled.") }.keyboardShortcut(.cancelAction)
                }
            }
            .padding(12)
            .background(.background, in: RoundedRectangle(cornerRadius: 10))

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
        .padding(.horizontal, 22)
        .padding(.bottom, 20)
        .padding(.top, 6)
        .frame(width: 554)
        .background(Color(nsColor: .windowBackgroundColor))
        .onChange(of: state.canSend, initial: true) { _, enabled in editing = enabled }
    }

    private var transcript: some View {
        ScrollViewReader { scroll in
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if state.messages.isEmpty && !stopped {
                        Text("What would you like to plan?").font(.title3.weight(.medium))
                        Text("Try a question or choose a starting point.")
                            .foregroundStyle(.secondary)
                        ForEach(["Open Calculator", "Open my browser", "Open AI_RD in VS Code", "Summarize a sample",
                                 "What is my preferred sample?"], id: \.self) { example in
                            Button(example) {
                                state.draft = example
                                editing = true
                            }
                            .disabled(!state.canSend)
                        }
                    }
                    ForEach(state.messages) { line in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(line.role.rawValue).font(.caption.bold())
                                .foregroundStyle(line.role == .problem ? Color.red : Color.secondary)
                            Text(verbatim: line.text)
                                .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.vertical, 8).padding(.horizontal, 12)
                        .background(line.role == .user ? Color.accentColor.opacity(0.13)
                                                      : Color.secondary.opacity(0.08),
                                    in: RoundedRectangle(cornerRadius: 12))
                        .frame(maxWidth: .infinity, alignment: line.role == .user ? .trailing : .leading)
                        .id(line.id)
                    }
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .onChange(of: state.messages.last?.id) { _, id in
                if let id { scroll.scrollTo(id, anchor: .bottom) }
            }
        }
        .frame(height: 248)
        .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
    }

    private func approvalCard(_ plan: ActionProposal) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("Review action", systemImage: "lock.shield").font(.headline)
                Spacer()
                TimelineView(.periodic(from: .now, by: 1)) { tick in
                    let seconds = max(0, Int(ceil(plan.expires.timeIntervalSince(tick.date))))
                    Text("Expires in \(seconds)s").font(.callout.monospacedDigit())
                }
            }
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    Text(verbatim: plan.title).font(.title3.bold())
                    Text(verbatim: plan.details).font(.system(.callout, design: .monospaced))
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                    Text(plan.target.risk).font(.callout.weight(.medium))
                    Text("One request only. Approval cannot be reused.")
                        .foregroundStyle(.secondary)
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                Button("Decline") { decide(plan, false) }.keyboardShortcut(.cancelAction)
                Spacer()
                Button("Approve once") { decide(plan, true) }
                    .buttonStyle(.borderedProminent)
            }.controlSize(.large)
        }
        .padding(16).frame(height: 248)
        .background(.background, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.accentColor))
    }

    private var composer: some View {
        HStack(spacing: 10) {
            if state.mic != .off {
                Text(voiceStatus).fontWeight(.medium)
                Spacer()
                if state.mic == .recording {
                    Button("Finish") { voice.finish() }.buttonStyle(.borderedProminent)
                }
            } else if state.pending != nil {
                ProgressView().controlSize(.small)
                Text(state.cancelRequested ? "Canceling…" :
                    state.executing == nil ? "Waiting for FRIDAY…" : "Checking action and verifying result…")
                    .foregroundStyle(.secondary)
                Spacer()
                Button("Cancel", action: reset).keyboardShortcut(.cancelAction)
                    .disabled(state.cancelRequested)
                    .help("Interrupt the request. An already dispatched action cannot be undone.")
            } else {
                TextField("Ask FRIDAY…", text: $state.draft)
                    .textFieldStyle(.plain).focused($editing)
                    .autocorrectionDisabled()
                    .disabled(!state.canSend)
                    .onSubmit(send)
                let count = state.draft.unicodeScalars.count
                if count > 350 {
                    Text("\(count)/400").font(.caption.monospacedDigit())
                        .foregroundStyle(count > 400 ? Color.red : Color.secondary)
                }
                Button("Send", systemImage: "arrow.up.circle.fill", action: send)
                    .buttonStyle(.borderedProminent)
                    .disabled(!state.canSend || state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .frame(height: 30)
        .padding(.horizontal, 12).padding(.vertical, 6)
        .background(.background, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10)
            .stroke(editing ? Color.accentColor : Color.secondary.opacity(0.25)))
    }

    private var voiceStatus: String {
        switch state.mic {
        case .off: return ""
        case .permission: return "Waiting for your macOS permission decision…"
        case .checking: return "Checking local speech and authorization…"
        case .starting: return "Starting the microphone…"
        case .recording: return "Listening… Speak now, then press Finish."
        case .transcribing: return "Microphone off. Recognizing on this Mac…"
        }
    }

    private var statusDetail: String {
        if stopped { return "FRIDAY is stopped. Check any interrupted action. Quit and reopen the app to reset it." }
        switch state.worker {
        case .invalid: return "Worker validation failed. Check the local installation and rebuild from trusted source."
        case .unavailable: return "Worker recovery stopped. Check the installation before reopening FRIDAY."
        case .ready: return "Talk starts one local English command. Audio stays on this Mac. Review the target before approving."
        default: return "Waiting for a local worker connection. Messages are never resent automatically."
        }
    }

    private func microphone(_ name: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(name).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.callout.weight(.medium))
        }
        .accessibilityElement(children: .combine)
    }
}
