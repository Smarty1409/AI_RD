// Short-lived, on-device English recognition. No audio files, downloads or network client.
import Foundation
import Speech
@preconcurrency import AVFoundation

enum VoiceError: Int, Error {
    case unavailable = 10, denied, input, recognition, stopped
}

func mark(_ text: String) {
    FileHandle.standardError.write(Data((text + "\n").utf8))
}

// Copy a bounded mono channel before returning the input buffer to AVAudioEngine.
final class Clip: @unchecked Sendable {
    private let lock = NSLock()
    private var values = [Float]()
    private let limit: Int

    init(_ limit: Int) {
        self.limit = limit
        values.reserveCapacity(limit)
    }

    func append(_ channel: UnsafePointer<Float>, _ frames: Int) {
        lock.withLock {
            let count = min(limit - values.count, frames)
            values.append(contentsOf: UnsafeBufferPointer(start: channel, count: count))
        }
    }

    var frameCount: Int { lock.withLock { values.count } }

    func snapshot() -> [Float] { lock.withLock { values } }
}

func installInputTap(_ input: AVAudioInputNode, format: AVAudioFormat, clip: Clip) throws {
    #if compiler(>=6.4)
    if #available(macOS 27.0, *) {
        try input.installAudioTap(onBus: 0, bufferSize: 2048, format: format) { buffer, _ in
            buffer.withUnsafeAudioBufferList { list in
                if let data = list.pointee.mBuffers.mData {
                    clip.append(data.assumingMemoryBound(to: Float.self), buffer.frameLength)
                }
            }
        }
    } else {
        input.installTap(onBus: 0, bufferSize: 2048, format: format) { buffer, _ in
            if let data = buffer.floatChannelData?[0] { clip.append(data, Int(buffer.frameLength)) }
        }
    }
    #else
    input.installTap(onBus: 0, bufferSize: 2048, format: format) { buffer, _ in
        if let data = buffer.floatChannelData?[0] { clip.append(data, Int(buffer.frameLength)) }
    }
    #endif
}

#if !SWIFT_PACKAGE
func capture(seconds: Int) async throws -> ([Float], Double) {
    guard (2...12).contains(seconds) else { throw VoiceError.input }
    if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
        mark("PERMISSION")
        guard await AVCaptureDevice.requestAccess(for: .audio) else { throw VoiceError.denied }
    }
    guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized,
          getppid() != 1 else { throw VoiceError.denied }
    let engine = AVAudioEngine()
    let input = engine.inputNode
    let format = input.outputFormat(forBus: 0)
    guard format.channelCount > 0, (8000...192000).contains(format.sampleRate),
          format.commonFormat == .pcmFormatFloat32, !format.isInterleaved else {
        throw VoiceError.input
    }
    let clip = Clip(Int(format.sampleRate) * seconds)
    try installInputTap(input, format: format, clip: clip)
    defer {
        engine.stop()
        input.removeTap(onBus: 0)
        mark("CLOSED")
    }
    try engine.start()
    mark("LISTENING")
    let end = ContinuousClock.now + .seconds(seconds)
    while ContinuousClock.now < end {
        guard getppid() != 1, engine.isRunning else { throw VoiceError.stopped }
        guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized else {
            throw VoiceError.denied
        }
        try await Task.sleep(for: .milliseconds(50))
    }
    return (clip.snapshot(), format.sampleRate)
}

#endif

func convert(_ values: [Float], rate: Double, to format: AVAudioFormat) throws -> AVAudioPCMBuffer {
    guard !values.isEmpty, values.count <= Int(rate) * 12,
          let source = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1),
          let input = AVAudioPCMBuffer(pcmFormat: source, frameCapacity: AVAudioFrameCount(values.count)),
          let channel = input.floatChannelData?[0],
          let converter = AVAudioConverter(from: source, to: format),
          let output = AVAudioPCMBuffer(pcmFormat: format,
              frameCapacity: AVAudioFrameCount(ceil(Double(values.count) * format.sampleRate / rate)) + 128)
    else { throw VoiceError.input }
    input.frameLength = input.frameCapacity
    values.withUnsafeBufferPointer { channel.update(from: $0.baseAddress!, count: $0.count) }
    var sent = false
    var error: NSError?
    let status = converter.convert(to: output, error: &error) { _, state in
        if sent { state.pointee = .endOfStream; return nil }
        sent = true
        state.pointee = .haveData
        return input
    }
    guard status != .error, output.frameLength > 0 else { throw VoiceError.input }
    return output
}

struct Transcript: Encodable, Sendable {
    let text: String
    let confidence: [Double]
}

// Reject near-silence, heavy clipping and stationary noise before inference.
// Window-level contrast is a heuristic, not an estimate of speech intelligibility.
func usable(_ values: [Float], rate: Double) -> Bool {
    let width = Int(rate / 50)
    guard values.count >= width * 12, values.count <= Int(rate) * 12 else { return false }
    var power = [Float]()
    var clipped = 0
    for start in stride(from: 0, through: values.count - width, by: width) {
        var sum: Float = 0
        for v in values[start..<(start + width)] {
            if !v.isFinite { return false }
            if abs(v) >= 0.999 { clipped += 1 }
            sum += v * v
        }
        power.append(sum / Float(width))
    }
    power.sort()
    let high = power[power.count * 95 / 100]
    let floor = power[power.count / 10]
    return high > 0.00001 && high > 8 * floor && clipped * 50 < values.count
}

@available(macOS 26.0, *)
func transcribe(_ values: [Float], rate: Double) async throws -> Transcript {
    let transcriber = SpeechTranscriber(locale: Locale(identifier: "en_US"),
        transcriptionOptions: [], reportingOptions: [], attributeOptions: [.transcriptionConfidence])
    let analyzer = SpeechAnalyzer(modules: [transcriber])
    let context = AnalysisContext()
    context.contextualStrings[.general] = ["Hey Friday", "AI RD", "VS Code", "pendulum", "sine"]
    try await analyzer.setContext(context)
    guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber])
        else { throw VoiceError.unavailable }
    let pcm = try convert(values, rate: rate, to: format)
    let stream = AsyncStream<AnalyzerInput> { continuation in
        continuation.yield(AnalyzerInput(buffer: pcm))
        continuation.finish()
    }
    let results = Task {
        var parts = [String]()
        var scores = [Double]()
        for try await result in transcriber.results {
            let text = result.text
            parts.append(String(text.characters))
            for run in text.runs {
                if text[run.range].characters.contains(where: { $0.isLetter || $0.isNumber }) {
                    scores.append(run.transcriptionConfidence ?? 0)
                }
            }
        }
        return Transcript(text: parts.joined(separator: " "), confidence: scores)
    }
    if let end = try await analyzer.analyzeSequence(stream) {
        try await analyzer.finalizeAndFinish(through: end)
    } else {
        await analyzer.cancelAndFinishNow()
        throw VoiceError.input
    }
    return try await results.value
}

#if !SWIFT_PACKAGE
@main
struct SpeechHelper {
    static func main() async {
        do {
            guard #available(macOS 26.0, *), SpeechTranscriber.isAvailable,
                  await SpeechTranscriber.installedLocales.contains(where: { $0.identifier == "en_US" })
                else { throw VoiceError.unavailable }
            let args = CommandLine.arguments
            let values: [Float]
            let rate: Double
            if args.count == 2 && args[1] == "pcm" {
                let data = FileHandle.standardInput.readDataToEndOfFile()
                guard data.count <= 384000, data.count % 2 == 0 else { throw VoiceError.input }
                values = data.withUnsafeBytes { raw in
                    raw.bindMemory(to: Int16.self).map { Float(Int16(littleEndian: $0)) / 32768 }
                }
                rate = 16000
            } else if args.count == 3 && args[1] == "listen", let seconds = Int(args[2]) {
                (values, rate) = try await capture(seconds: seconds)
            } else { throw VoiceError.input }
            guard usable(values, rate: rate) else { throw VoiceError.input }
            let result = try await transcribe(values, rate: rate)
            FileHandle.standardOutput.write(try JSONEncoder().encode(result))
        } catch let error as VoiceError { exit(Int32(error.rawValue)) }
          catch { exit(Int32(VoiceError.recognition.rawValue)) }
    }
}
#endif
