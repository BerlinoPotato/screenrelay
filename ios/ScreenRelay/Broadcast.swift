import AVFoundation
import HaishinKit
import RTMPHaishinKit
@preconcurrency import ScreenCaptureKit
import VideoToolbox

// Apple calls both protocols from its own queues. Each observer belongs to one share attempt.
private final class PickerObserver: NSObject, SCContentSharingPickerObserver {
    weak var owner: Broadcast?
    init(_ owner: Broadcast) { self.owner = owner }

    func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter, for stream: SCStream?) {
        Task { @MainActor in owner?.selected(filter) }
    }
    func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        Task { @MainActor in owner?.cancelPicker() }
    }
    func contentSharingPickerStartDidFailWithError(_ error: Error) {
        Task { @MainActor in owner?.finish("Screen sharing is unavailable. Check the app’s Screen Recording permission.") }
    }
}

private final class CaptureOutput: NSObject, SCStreamOutput, SCStreamDelegate {
    let pictures = AsyncStream<CMSampleBuffer>.makeStream(bufferingPolicy: .bufferingNewest(2))
    let sounds = AsyncStream<CMSampleBuffer>.makeStream(bufferingPolicy: .bufferingNewest(12))
    weak var owner: Broadcast?
    init(_ owner: Broadcast) { self.owner = owner }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard sample.isValid, CMSampleBufferDataIsReady(sample) else { return }
        switch type {
        case .screen: pictures.continuation.yield(sample)
        case .audio: sounds.continuation.yield(sample)
        default: break
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        Task { @MainActor in owner?.finish("Screen sharing ended.") }
    }

    func close() {
        pictures.continuation.finish()
        sounds.continuation.finish()
    }
}

@MainActor
final class Broadcast {
    enum Stage { case picker, starting, sharing, stopping }
    private let destination: Destination
    private let onStage: (Stage) -> Void
    private let onEnd: (String?) -> Void
    private var stage = Stage.picker
    private let connection: RTMPConnection
    private let stream: RTMPStream
    private let picker = SCContentSharingPicker.shared
    private var observer: PickerObserver?
    private var output: CaptureOutput?
    private var capture: SCStream?
    private var workers: [Task<Void, Never>] = []
    private var deadline: Task<Void, Never>?

    init(_ destination: Destination, onStage: @escaping (Stage) -> Void, onEnd: @escaping (String?) -> Void) {
        self.destination = destination
        self.onStage = onStage
        self.onEnd = onEnd
        let connection = RTMPConnection(requestTimeout: 5_000)
        self.connection = connection
        stream = RTMPStream(connection: connection)
    }

    func present() {
        let observer = PickerObserver(self)
        self.observer = observer
        var config = SCContentSharingPickerConfiguration()
        config.showsMicrophoneControl = false
        config.showsCameraControl = false
        picker.defaultConfiguration = config
        picker.add(observer)
        picker.isActive = true
        onStage(.picker)
        picker.present()
    }

    fileprivate func cancelPicker() {
        if stage == .picker { finish(nil) }
    }

    fileprivate func selected(_ filter: SCContentFilter) {
        guard stage == .picker else { return }
        stage = .starting
        onStage(.starting)
        deadline = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(18)) } catch { return }
            self?.finish("The receiver did not answer. Check the laptop viewer and try again.")
        }
        Task { await start(filter) }
    }

    private func start(_ filter: SCContentFilter) async {
        do {
            try await stream.setAudioSettings(AudioCodecSettings(bitRate: 128_000, sampleRate: 48_000, format: .aac))
            await stream.setVideoInputBufferCounts(2)
            let statuses = await connection.status
            guard stage == .starting else { return }
            workers.append(Task { [weak self] in
                for await event in statuses {
                    guard !Task.isCancelled else { return }
                    if event.code == RTMPConnection.Code.connectClosed.rawValue || event.level == "error" {
                        self?.finish("The receiver disconnected. Check the laptop viewer.")
                        return
                    }
                }
            })
            _ = try await connection.connect(destination.server.absoluteString)
            guard stage == .starting else { try? await connection.close(); return }
            _ = try await stream.publish(destination.key)
            guard stage == .starting else { try? await connection.close(); return }
            let output = CaptureOutput(self)
            self.output = output
            let config = SCStreamConfiguration()
            config.capturesAudio = true
            config.sampleRate = 48000
            config.channelCount = 2
            // Leave the capture size at its device default. The encoder consumes the oriented sample size.
            let capture = SCStream(filter: filter, configuration: config, delegate: output)
            self.capture = capture
            let queue = DispatchQueue(label: "ScreenRelay.capture", qos: .userInitiated)
            try capture.addStreamOutput(output, type: .screen, sampleHandlerQueue: queue)
            try capture.addStreamOutput(output, type: .audio, sampleHandlerQueue: queue)
            startWorkers(output)
            try await capture.startCapture()
            guard stage == .starting else { try? await capture.stopCapture(); return }
            deadline?.cancel()
            stage = .sharing
            onStage(.sharing)
        } catch {
            finish("Sharing could not start. Check that the laptop is waiting and another device is not sharing.")
        }
    }

    private func startWorkers(_ output: CaptureOutput) {
        workers.append(Task.detached(priority: .userInitiated) { [weak self, stream] in
            let converter = FrameEncoderInput()
            var previousSize = CGSize.zero
            var lastPTS: CMTime?
            for await sample in output.pictures.stream {
                guard !Task.isCancelled else { return }
                let pts = sample.presentationTimeStamp
                if let lastPTS, pts >= lastPTS, (pts - lastPTS).seconds < (1.0 / 30.0) - 0.001 { continue }
                guard let (video, size) = converter.video(sample) else { continue }
                if size != previousSize {
                    let settings = VideoCodecSettings(videoSize: size, bitRate: 3_000_000,
                        profileLevel: kVTProfileLevel_H264_Main_AutoLevel as String,
                        scalingMode: .letterbox, maxKeyFrameIntervalDuration: 1,
                        allowFrameReordering: false, expectedFrameRate: 30)
                    do { try await stream.setVideoSettings(settings) } catch {
                        await self?.finish("The video encoder could not start.")
                        return
                    }
                    previousSize = size
                }
                await stream.append(video)
                lastPTS = pts
            }
        })
        workers.append(Task.detached(priority: .userInitiated) { [stream] in
            for await sample in output.sounds.stream {
                guard !Task.isCancelled else { return }
                if let (pcm, when) = FrameEncoderInput.audio(sample) {
                    await stream.append(pcm, when: when)
                }
            }
        })
    }

    func finish(_ message: String?) {
        guard stage != .stopping else { return }
        stage = .stopping
        onStage(.stopping)
        if let observer { picker.remove(observer) }
        observer = nil
        picker.isActive = false
        deadline?.cancel()
        workers.forEach { $0.cancel() }
        workers.removeAll()
        output?.close()
        let oldCapture = capture
        capture = nil
        Task {
            if let oldCapture { try? await oldCapture.stopCapture() }
            if let oldCapture, let output {
                try? oldCapture.removeStreamOutput(output, type: .screen)
                try? oldCapture.removeStreamOutput(output, type: .audio)
            }
            output = nil
            try? await connection.close()
            onEnd(message)
        }
    }
}
