import AVFoundation
import ScreenCaptureKit

@main
enum FrameTests {
    static func main() throws {
        let original: [UInt32] = [0xffff0000, 0xff00ff00, 0xff0000ff, 0xffffffff]
        var pixel: CVPixelBuffer?
        let options = [kCVPixelBufferIOSurfacePropertiesKey as String: [:] as [String: Any]] as CFDictionary
        precondition(CVPixelBufferCreate(nil, 32, 64, kCVPixelFormatType_32BGRA, options, &pixel) == kCVReturnSuccess)
        let input = pixel!
        CVPixelBufferLockBaseAddress(input, [])
        for y in 0..<64 {
            let row = CVPixelBufferGetBaseAddress(input)!.advanced(by: y * CVPixelBufferGetBytesPerRow(input))
                .assumingMemoryBound(to: UInt32.self)
            for x in 0..<32 { row[x] = original[(y < 32 ? 0 : 2) + (x < 16 ? 0 : 1)] }
        }
        CVPixelBufferUnlockBaseAddress(input, [])
        var format: CMVideoFormatDescription?
        precondition(CMVideoFormatDescriptionCreateForImageBuffer(allocator: nil, imageBuffer: input,
            formatDescriptionOut: &format) == noErr)
        var timing = CMSampleTimingInfo(duration: CMTime(value: 1, timescale: 30),
            presentationTimeStamp: CMTime(value: 9, timescale: 1), decodeTimeStamp: .invalid)
        var raw: CMSampleBuffer?
        precondition(CMSampleBufferCreateReadyWithImageBuffer(allocator: nil, imageBuffer: input,
            formatDescription: format!, sampleTiming: &timing, sampleBufferOut: &raw) == noErr)
        let sample = raw!
        let converter = FrameEncoderInput()
        func cornerColors(_ sample: CMSampleBuffer) -> [UInt32] {
            let frame = sample.imageBuffer!
            let width = CVPixelBufferGetWidth(frame), height = CVPixelBufferGetHeight(frame)
            CVPixelBufferLockBaseAddress(frame, .readOnly)
            defer { CVPixelBufferUnlockBaseAddress(frame, .readOnly) }
            return [(1, 1), (width-2, 1), (1, height-2), (width-2, height-2)].map { x, y in
                CVPixelBufferGetBaseAddress(frame)!.advanced(by: y * CVPixelBufferGetBytesPerRow(frame))
                    .assumingMemoryBound(to: UInt32.self)[x]
            }
        }
        let (upright, portrait) = converter.video(sample)!
        precondition(portrait == CGSize(width: 32, height: 64) && cornerColors(upright) == original)
        let attachments = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: true)!
        let dict = unsafeBitCast(CFArrayGetValueAtIndex(attachments, 0), to: CFMutableDictionary.self)
        let key = SCStreamFrameInfo.videoOrientation.rawValue as CFString
        let right = NSNumber(value: 6)
        CFDictionarySetValue(dict, Unmanaged.passUnretained(key).toOpaque(), Unmanaged.passUnretained(right).toOpaque())
        let (rotated, landscape) = converter.video(sample)!
        precondition(landscape == CGSize(width: 64, height: 32))
        precondition(cornerColors(rotated) == [original[2], original[0], original[3], original[1]])
        precondition(rotated.presentationTimeStamp == timing.presentationTimeStamp)

        let pcmFormat = AVAudioFormat(standardFormatWithSampleRate: 48000, channels: 2)!
        let pcm = AVAudioPCMBuffer(pcmFormat: pcmFormat, frameCapacity: 480)!
        pcm.frameLength = 480
        for i in 0..<480 {
            pcm.floatChannelData![0][i] = 0.25
            pcm.floatChannelData![1][i] = -0.5
        }
        var audio: CMSampleBuffer?
        precondition(CMAudioSampleBufferCreateWithPacketDescriptions(allocator: nil, dataBuffer: nil,
            dataReady: false, makeDataReadyCallback: nil, refcon: nil, formatDescription: pcmFormat.formatDescription,
            sampleCount: 480, presentationTimeStamp: timing.presentationTimeStamp,
            packetDescriptions: nil, sampleBufferOut: &audio) == noErr)
        precondition(CMSampleBufferSetDataBufferFromAudioBufferList(audio!, blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil, flags: 0, bufferList: pcm.audioBufferList) == noErr)
        let (converted, time) = FrameEncoderInput.audio(audio!)!
        precondition(converted.frameLength == 480 && time.sampleTime == 432000)
        precondition(converted.floatChannelData![0][42] == 0.25 && converted.floatChannelData![1][42] == -0.5)
        print("Real Core Image frame rotation, corner preservation, stereo PCM and timestamps passed.")
    }
}
