import AVFoundation
import Observation

enum MicrophonePermission: String {
    case undetermined = "Not determined"
    case authorized = "Allowed"
    case denied = "Denied"
    case restricted = "Restricted"
    case unknown = "Unknown"

    init(_ status: AVAuthorizationStatus) {
        switch status {
        case .notDetermined: self = .undetermined
        case .authorized: self = .authorized
        case .denied: self = .denied
        case .restricted: self = .restricted
        @unknown default: self = .unknown
        }
    }

    // Read the OS setting only. This shell never requests access or opens an audio device.
    static func current() -> Self {
        Self(AVCaptureDevice.authorizationStatus(for: .audio))
    }
}

@MainActor @Observable
final class ShellState {
    enum Phase: String {
        case ready = "Ready"
        case stopped = "Emergency stop active"
        case quitting = "Shutting down"
    }

    private(set) var phase = Phase.ready
    var permission: MicrophonePermission

    private(set) var worker = WorkerStatus.offline
    var workerStatus: String { worker.rawValue }

    func reportWorker(_ status: WorkerStatus) {
        guard phase == .ready else { return }
        worker = status
    }

    // These are build capabilities. An OS permission alone cannot change them.
    let inputStatus = "Disabled"
    let recordingStatus = "Not recording"

    @ObservationIgnored private var stopHandlers: [@MainActor () -> Void] = []

    init(permission: MicrophonePermission) {
        self.permission = permission
    }

    // Only synchronous local cleanup belongs here. Never wait on a worker.
    func onStop(_ handler: @escaping @MainActor () -> Void) {
        guard phase == .ready else {
            handler()
            return
        }
        stopHandlers.append(handler)
    }

    func emergencyStop() {
        guard phase == .ready else { return }
        phase = .stopped
        worker = .stopped
        let handlers = stopHandlers
        stopHandlers.removeAll()
        for handler in handlers { handler() }
    }

    func prepareToQuit() {
        emergencyStop()
        phase = .quitting
    }
}
