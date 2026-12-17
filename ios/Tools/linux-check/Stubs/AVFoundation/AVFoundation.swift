// Stand-in for the AVFoundation names the app uses: the microphone, the
// speaker and the camera. Part of the Linux check.
@_exported import Foundation
import UIKit

public typealias AVAudioFrameCount = UInt32
public typealias AVAudioPacketCount = UInt32
public typealias AVAudioNodeBus = Int
public typealias AVAudioChannelCount = UInt32

public enum AVAudioCommonFormat: UInt { case otherFormat, pcmFormatFloat32, pcmFormatFloat64, pcmFormatInt16, pcmFormatInt32 }

open class AVAudioFormat: NSObject {
    public init?(commonFormat: AVAudioCommonFormat, sampleRate: Double, channels: AVAudioChannelCount, interleaved: Bool) {}
    public init?(standardFormatWithSampleRate: Double, channels: AVAudioChannelCount) {}
    public var sampleRate: Double { 0 }
    public var channelCount: AVAudioChannelCount { 0 }
}

open class AVAudioBuffer: NSObject {}

open class AVAudioPCMBuffer: AVAudioBuffer {
    public init?(pcmFormat: AVAudioFormat, frameCapacity: AVAudioFrameCount) {}
    public var frameLength: AVAudioFrameCount = 0
    public var frameCapacity: AVAudioFrameCount { 0 }
    public var int16ChannelData: UnsafePointer<UnsafeMutablePointer<Int16>>? { nil }
    public var floatChannelData: UnsafePointer<UnsafeMutablePointer<Float>>? { nil }
}

public enum AVAudioConverterInputStatus: Int { case haveData, noDataNow, endOfStream }
public enum AVAudioConverterOutputStatus: Int { case haveData, inputRanDry, endOfStream, error }
public typealias AVAudioConverterInputBlock =
    (AVAudioPacketCount, UnsafeMutablePointer<AVAudioConverterInputStatus>) -> AVAudioBuffer?

open class AVAudioConverter: NSObject {
    public init?(from: AVAudioFormat, to: AVAudioFormat) {}
    public func convert(to outputBuffer: AVAudioBuffer, error outError: UnsafeMutablePointer<NSError?>?,
                        withInputFrom inputBlock: @escaping AVAudioConverterInputBlock) -> AVAudioConverterOutputStatus { .error }
}

public class AVAudioTime: NSObject {}
public typealias AVAudioNodeTapBlock = (AVAudioPCMBuffer, AVAudioTime) -> Void

open class AVAudioNode: NSObject {
    public func outputFormat(forBus bus: AVAudioNodeBus) -> AVAudioFormat { fatalError() }
    public func installTap(onBus bus: AVAudioNodeBus, bufferSize: AVAudioFrameCount, format: AVAudioFormat?,
                           block tapBlock: @escaping AVAudioNodeTapBlock) {}
    public func removeTap(onBus bus: AVAudioNodeBus) {}
}

open class AVAudioInputNode: AVAudioNode {}
open class AVAudioMixerNode: AVAudioNode {}

public enum AVAudioPlayerNodeCompletionCallbackType: Int { case dataConsumed, dataRendered, dataPlayedBack }
public typealias AVAudioPlayerNodeCompletionHandler = (AVAudioPlayerNodeCompletionCallbackType) -> Void

open class AVAudioPlayerNode: AVAudioNode {
    public override init() {}
    public func scheduleBuffer(_ buffer: AVAudioPCMBuffer, completionCallbackType: AVAudioPlayerNodeCompletionCallbackType,
                               completionHandler: AVAudioPlayerNodeCompletionHandler? = nil) {}
    public func play() {}
    public func stop() {}
    public func pause() {}
    public var isPlaying: Bool { false }
}

open class AVAudioEngine: NSObject {
    public override init() {}
    public var inputNode: AVAudioInputNode { fatalError() }
    public var mainMixerNode: AVAudioMixerNode { fatalError() }
    public func attach(_ node: AVAudioNode) {}
    public func connect(_ node1: AVAudioNode, to node2: AVAudioNode, format: AVAudioFormat?) {}
    public func prepare() {}
    public func start() throws {}
    public func stop() {}
    public func pause() {}
    public var isRunning: Bool { false }
}

extension Notification.Name {
    public static let AVAudioEngineConfigurationChange = Notification.Name("AVAudioEngineConfigurationChange")
}

open class AVAudioSession: NSObject {
    public static func sharedInstance() -> AVAudioSession { AVAudioSession() }

    public enum RecordPermission: UInt { case undetermined, denied, granted }
    public var recordPermission: RecordPermission { .undetermined }
    public func requestRecordPermission(_ response: @escaping (Bool) -> Void) {}

    public struct Category: Equatable {
        public static let playAndRecord = Category()
        public static let playback = Category()
    }

    public struct Mode: Equatable {
        public static let `default` = Mode()
        public static let voiceChat = Mode()
    }

    public struct CategoryOptions: OptionSet {
        public let rawValue: UInt
        public init(rawValue: UInt) { self.rawValue = rawValue }
        public static let defaultToSpeaker = CategoryOptions(rawValue: 1)
        public static let allowBluetooth = CategoryOptions(rawValue: 2)
    }

    public struct SetActiveOptions: OptionSet {
        public let rawValue: UInt
        public init(rawValue: UInt) { self.rawValue = rawValue }
        public static let notifyOthersOnDeactivation = SetActiveOptions(rawValue: 1)
    }

    public func setCategory(_ category: Category, mode: Mode, options: CategoryOptions = []) throws {}
    public func setActive(_ active: Bool, options: SetActiveOptions = []) throws {}
    public func setAllowHapticsAndSystemSoundsDuringRecording(_ inValue: Bool) throws {}

    public static let interruptionNotification = Notification.Name("AVAudioSessionInterruptionNotification")
    public enum InterruptionType: UInt { case ended = 0, began = 1 }
}

public let AVAudioSessionInterruptionTypeKey = "AVAudioSessionInterruptionTypeKey"

// MARK: The camera

public struct AVMediaType: Hashable {
    public static let video = AVMediaType(), audio = AVMediaType()
}

public enum AVAuthorizationStatus: Int { case notDetermined, restricted, denied, authorized }

open class AVCaptureDevice: NSObject {
    public class func authorizationStatus(for mediaType: AVMediaType) -> AVAuthorizationStatus { .notDetermined }
    public class func requestAccess(for mediaType: AVMediaType, completionHandler handler: @escaping @Sendable (Bool) -> Void) {}
    public class func `default`(for mediaType: AVMediaType) -> AVCaptureDevice? { nil }
}

open class AVCaptureInput: NSObject {}

open class AVCaptureDeviceInput: AVCaptureInput {
    public init(device: AVCaptureDevice) throws {}
}

open class AVCaptureOutput: NSObject {}
open class AVCaptureConnection: NSObject {}

open class AVMetadataObject: NSObject {
    public struct ObjectType: Hashable {
        public static let qr = ObjectType(), ean13 = ObjectType(), code128 = ObjectType()
    }
    public var type: ObjectType { .qr }
}

open class AVMetadataMachineReadableCodeObject: AVMetadataObject {
    public var stringValue: String? { nil }
}

public protocol AVCaptureMetadataOutputObjectsDelegate: NSObjectProtocol {
    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject],
                        from connection: AVCaptureConnection)
}

open class AVCaptureMetadataOutput: AVCaptureOutput {
    public override init() {}
    public func setMetadataObjectsDelegate(_ objectsDelegate: (any AVCaptureMetadataOutputObjectsDelegate)?,
                                           queue objectsCallbackQueue: DispatchQueue?) {}
    public var availableMetadataObjectTypes: [AVMetadataObject.ObjectType] { [] }
    public var metadataObjectTypes: [AVMetadataObject.ObjectType]! = []
}

open class AVCaptureSession: NSObject, @unchecked Sendable {
    public override init() {}
    public func canAddInput(_ input: AVCaptureInput) -> Bool { false }
    public func addInput(_ input: AVCaptureInput) {}
    public func canAddOutput(_ output: AVCaptureOutput) -> Bool { false }
    public func addOutput(_ output: AVCaptureOutput) {}
    public func startRunning() {}
    public func stopRunning() {}
    public var isRunning: Bool { false }
}

public struct AVLayerVideoGravity: Hashable {
    public static let resizeAspectFill = AVLayerVideoGravity(), resizeAspect = AVLayerVideoGravity()
}

open class AVCaptureVideoPreviewLayer: CALayer {
    public init(session: AVCaptureSession) {}
    public var videoGravity: AVLayerVideoGravity = .resizeAspect
}
