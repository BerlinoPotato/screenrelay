import AVFoundation
import CoreImage
import ImageIO
import ScreenCaptureKit

// ScreenCaptureKit supplies orientation in the sample's attachment dictionary.
// RTMP has no equivalent for Web playback, so apply it to the pixels before encoding.
final class FrameEncoderInput {
    private let context = CIContext(options: [.cacheIntermediates: false])
    private var pool: CVPixelBufferPool?
    private var poolSize = CGSize.zero

    func video(_ source: CMSampleBuffer) -> (CMSampleBuffer, CGSize)? {
        guard let input = source.imageBuffer else { return nil }
        let attachments = (CMSampleBufferGetSampleAttachmentsArray(source, createIfNecessary: false)
            as? [[SCStreamFrameInfo: Any]])?.first
        let raw = (attachments?[.videoOrientation] as? NSNumber)?.uint32Value ?? 1
        let orientation = CGImagePropertyOrientation(rawValue: raw) ?? .up
        let size = sr_frame_size(Int32(CVPixelBufferGetWidth(input)), Int32(CVPixelBufferGetHeight(input)),
                                 Int32(orientation.rawValue))
        guard size.width > 0, size.height > 0 else { return nil }
        let target = CGSize(width: Int(size.width), height: Int(size.height))
        if target != poolSize {
            pool = nil
            let attrs: [String: Any] = [
                kCVPixelBufferWidthKey as String: Int(size.width),
                kCVPixelBufferHeightKey as String: Int(size.height),
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
                kCVPixelBufferIOSurfacePropertiesKey as String: [:] as [String: Any]
            ]
            guard CVPixelBufferPoolCreate(nil, nil, attrs as CFDictionary, &pool) == kCVReturnSuccess else { return nil }
            poolSize = target
        }
        guard let pool else { return nil }
        var output: CVPixelBuffer?
        let limit = [kCVPixelBufferPoolAllocationThresholdKey as String: 5] as CFDictionary
        guard CVPixelBufferPoolCreatePixelBufferWithAuxAttributes(nil, pool, limit, &output) == kCVReturnSuccess,
              let output else { return nil }
        let oriented = CIImage(cvPixelBuffer: input).oriented(orientation)
        let extent = oriented.extent
        let image = oriented.transformed(by: CGAffineTransform(translationX: -extent.minX, y: -extent.minY))
            .transformed(by: CGAffineTransform(scaleX: target.width / extent.width, y: target.height / extent.height))
        context.render(image, to: output, bounds: CGRect(origin: .zero, size: target),
                       colorSpace: CGColorSpace(name: CGColorSpace.sRGB))
        var format: CMVideoFormatDescription?
        guard CMVideoFormatDescriptionCreateForImageBuffer(allocator: kCFAllocatorDefault, imageBuffer: output,
              formatDescriptionOut: &format) == noErr, let format else { return nil }
        var timing = CMSampleTimingInfo(duration: source.duration, presentationTimeStamp: source.presentationTimeStamp,
                                        decodeTimeStamp: .invalid)
        var buffer: CMSampleBuffer?
        guard CMSampleBufferCreateReadyWithImageBuffer(allocator: kCFAllocatorDefault, imageBuffer: output,
              formatDescription: format, sampleTiming: &timing, sampleBufferOut: &buffer) == noErr,
              let buffer else { return nil }
        return (buffer, target)
    }

    static func audio(_ source: CMSampleBuffer) -> (AVAudioPCMBuffer, AVAudioTime)? {
        guard let description = source.formatDescription,
              CMFormatDescriptionGetMediaSubType(description) == kAudioFormatLinearPCM,
              let format = AVAudioFormat(cmAudioFormatDescription: description) as AVAudioFormat?,
              source.numSamples > 0, source.numSamples <= 65536,
              let pcm = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(source.numSamples))
        else { return nil }
        pcm.frameLength = pcm.frameCapacity
        guard CMSampleBufferCopyPCMDataIntoAudioBufferList(source, at: 0, frameCount: Int32(pcm.frameLength),
              into: pcm.mutableAudioBufferList) == noErr else { return nil }
        let pts = source.presentationTimeStamp.seconds
        guard pts.isFinite, pts >= 0 else { return nil }
        let time = AVAudioTime(hostTime: AVAudioTime.hostTime(forSeconds: pts),
                               sampleTime: AVAudioFramePosition((pts * format.sampleRate).rounded()),
                               atRate: format.sampleRate)
        return (pcm, time)
    }
}
