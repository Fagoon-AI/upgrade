#if canImport(UIKit)
import AVFoundation
import Foundation
import UpgradeKit

/// The app's one audio session: it records and plays, through the speaker
/// unless headphones or a Bluetooth headset are connected.
enum AudioSession {
    enum Permission {
        case undetermined, denied, granted
    }

    static var permission: Permission {
        switch AVAudioSession.sharedInstance().recordPermission {
        case .granted: return .granted
        case .denied: return .denied
        default: return .undetermined
        }
    }

    /// Asks the user for the microphone. `done` runs on the main thread.
    static func requestPermission(_ done: @escaping (Bool) -> Void) {
        AVAudioSession.sharedInstance().requestRecordPermission { granted in
            DispatchQueue.main.async { done(granted) }
        }
    }

    static func activate() throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetooth])
        // Haptics are otherwise silenced while the microphone is open.
        try? session.setAllowHapticsAndSystemSoundsDuringRecording(true)
        try session.setActive(true)
    }

    static func deactivate() {
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }
}

/// Microphone audio waiting to be sent. The audio thread puts frames in; the
/// main thread takes them out. That keeps the frames in order, and lets the
/// main thread take every last one before it says "audio.end".
private final class MicQueue: @unchecked Sendable {
    private let lock = NSLock()
    private var chunker = PCMChunker()
    private var ready: [Data] = []
    private var level: Double = 0

    func add(_ audio: Data) {
        let loudness = PCM.level(of: audio)
        lock.lock()
        ready.append(contentsOf: chunker.append(audio))
        level = max(level, loudness)
        lock.unlock()
    }

    /// The whole frames recorded since the last call, and the loudest level
    /// among them. With `flush`, the last, shorter frame too.
    func take(flush: Bool) -> (frames: [Data], level: Double) {
        lock.lock()
        defer { lock.unlock() }
        var frames = ready
        ready = []
        if flush, let rest = chunker.flush() { frames.append(rest) }
        let loudest = level
        level = 0
        return (frames, loudest)
    }

    func clear() {
        lock.lock()
        ready = []
        _ = chunker.flush()
        level = 0
        lock.unlock()
    }
}

/// Turns whatever the microphone delivers into what the brain expects:
/// 16 kHz, mono, 16-bit. Used on the audio thread only.
private final class MicConverter: @unchecked Sendable {
    private let converter: AVAudioConverter
    private let output: AVAudioFormat
    private let ratio: Double

    init?(input: AVAudioFormat) {
        guard input.sampleRate > 0, input.channelCount > 0,
              let output = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Double(LiveProtocol.micRate),
                                         channels: 1, interleaved: true),
              let converter = AVAudioConverter(from: input, to: output) else { return nil }
        self.converter = converter
        self.output = output
        self.ratio = output.sampleRate / input.sampleRate
    }

    func convert(_ buffer: AVAudioPCMBuffer) -> Data? {
        guard buffer.frameLength > 0 else { return nil }
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 64
        guard let converted = AVAudioPCMBuffer(pcmFormat: output, frameCapacity: capacity) else { return nil }
        let source = OneBuffer(buffer)
        var problem: NSError?
        let status = converter.convert(to: converted, error: &problem) { _, inputStatus in
            if let next = source.take() {
                inputStatus.pointee = .haveData
                return next
            }
            inputStatus.pointee = .noDataNow
            return nil
        }
        guard status != .error, problem == nil, converted.frameLength > 0,
              let channels = converted.int16ChannelData else { return nil }
        let samples = UnsafeBufferPointer<Int16>(start: channels[0], count: Int(converted.frameLength))
        return PCM.data(fromInt16: samples)
    }
}

/// Hands a buffer to the converter once.
private final class OneBuffer: @unchecked Sendable {
    private var buffer: AVAudioPCMBuffer?

    init(_ buffer: AVAudioPCMBuffer) {
        self.buffer = buffer
    }

    func take() -> AVAudioPCMBuffer? {
        defer { buffer = nil }
        return buffer
    }
}

/// The microphone. Call it from the main thread; `onFrames`, `onLevel` and
/// `onFailure` run there too.
final class Microphone: @unchecked Sendable {
    /// Frames of 16 kHz mono 16-bit audio, in the order they were recorded.
    var onFrames: (([Data]) -> Void)?
    /// How loud the last stretch was, 0...1.
    var onLevel: ((Double) -> Void)?
    /// Recording stopped by itself: a phone call, or the audio route changed
    /// and it could not carry on.
    var onFailure: (() -> Void)?

    private(set) var isRunning = false
    private var engine: AVAudioEngine?
    private let queue = MicQueue()
    private var interruptionObserver: NSObjectProtocol?
    private var engineObserver: NSObjectProtocol?

    /// Opens the microphone. Throws when it cannot be opened.
    func start() throws {
        guard !isRunning else { return }
        try AudioSession.activate()
        queue.clear()
        try startEngine()
        isRunning = true
        interruptionObserver = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] note in
            // A phone call or another app took the audio.
            let kind = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
            if kind == AVAudioSession.InterruptionType.began.rawValue { self?.fail() }
        }
    }

    /// Closes the microphone. Audio not yet taken is dropped.
    func stop() {
        guard isRunning else { return }
        isRunning = false
        if let observer = interruptionObserver { NotificationCenter.default.removeObserver(observer) }
        interruptionObserver = nil
        stopEngine()
        queue.clear()
        onLevel?(0)
    }

    /// Hands over everything recorded so far, the last short frame included.
    func drain() {
        guard isRunning else { return }
        deliver(flush: true)
    }

    private func startEngine() throws {
        let engine = AVAudioEngine()
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard let converter = MicConverter(input: format) else {
            throw Problem("The microphone is not available right now.")
        }
        let queue = self.queue
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard let self = self, let audio = converter.convert(buffer) else { return }
            queue.add(audio)
            DispatchQueue.main.async { self.deliver(flush: false) }
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            throw error
        }
        self.engine = engine
        engineObserver = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in
            self?.routeChanged()
        }
    }

    private func stopEngine() {
        if let observer = engineObserver { NotificationCenter.default.removeObserver(observer) }
        engineObserver = nil
        engine?.inputNode.removeTap(onBus: 0)
        engine?.stop()
        engine = nil
    }

    private func deliver(flush: Bool) {
        guard isRunning else { return }
        let taken = queue.take(flush: flush)
        guard !taken.frames.isEmpty else { return }
        onFrames?(taken.frames)
        onLevel?(taken.level)
    }

    /// Headphones went in or out, or a Bluetooth headset connected: the
    /// microphone's format may have changed, so start again with the new one.
    private func routeChanged() {
        guard isRunning else { return }
        stopEngine()
        do {
            try startEngine()
        } catch {
            fail()
        }
    }

    private func fail() {
        guard isRunning else { return }
        stop()
        onFailure?()
    }
}

/// Plays the assistant's speech as it arrives. Call it from the main thread;
/// `onPlayingChanged` and `onLevel` run there too.
final class Speaker: @unchecked Sendable {
    /// Speech started or finished playing on this phone.
    var onPlayingChanged: ((Bool) -> Void)?
    /// How loud the speech is right now, 0...1.
    var onLevel: ((Double) -> Void)?

    private(set) var isPlaying = false
    private var engine: AVAudioEngine?
    private var player: AVAudioPlayerNode?
    private var format: AVAudioFormat?
    private var observer: NSObjectProtocol?
    private var assembler = PCMAssembler()
    /// Buffers handed to the player that have not finished playing.
    private var pending = 0
    /// More audio of this utterance may still arrive.
    private var open = false
    /// Goes up whenever playback is cut short: what was scheduled before no
    /// longer counts.
    private var generation = 0
    /// When everything scheduled so far should have been heard.
    private var expectedEnd = Date()

    /// Speech at `rate` samples per second is about to arrive.
    func begin(rate: Int) {
        assembler.reset()
        open = prepare(rate: rate)
    }

    /// More of the speech: 16-bit mono audio.
    func add(_ audio: Data) {
        guard open, let format = format else { return }
        schedule(PCM.floats(from: assembler.append(audio)), format: format)
    }

    /// The speech has all arrived.
    func end() {
        open = false
        if pending == 0 { setPlaying(false) }
    }

    /// Cuts the speech short.
    func stop() {
        generation += 1
        pending = 0
        open = false
        assembler.reset()
        player?.stop()
        setPlaying(false)
    }

    /// Plays the short sound that says "listening".
    func cue() {
        // At the rate the chain already runs at, so it need not be rebuilt.
        let rate = format.map { Int($0.sampleRate) } ?? LiveProtocol.micRate
        guard prepare(rate: rate), let format = format else { return }
        schedule(PCM.chime(rate: rate), format: format)
    }

    /// Lets go of the audio hardware.
    func shutDown() {
        stop()
        if let observer = observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        engine?.mainMixerNode.removeTap(onBus: 0)
        engine?.stop()
        engine = nil
        player = nil
        format = nil
    }

    /// Makes the chain ready to play audio at `rate`. False when it cannot.
    private func prepare(rate: Int) -> Bool {
        if let engine = engine, let player = player, let format = format, format.sampleRate == Double(rate) {
            return start(engine, player)
        }
        guard rate > 0, let format = AVAudioFormat(standardFormatWithSampleRate: Double(rate), channels: 1) else {
            return false
        }
        // The first time, or a different rate: build the chain afresh.
        shutDown()
        do {
            try AudioSession.activate()
        } catch {
            return false
        }
        let engine = AVAudioEngine()
        let player = AVAudioPlayerNode()
        engine.attach(player)
        engine.connect(player, to: engine.mainMixerNode, format: format)
        engine.mainMixerNode.installTap(onBus: 0, bufferSize: 1024, format: nil) { [weak self] buffer, _ in
            guard let self = self, let channels = buffer.floatChannelData, buffer.frameLength > 0 else { return }
            let samples = UnsafeBufferPointer<Float>(start: channels[0], count: Int(buffer.frameLength))
            let level = PCM.level(of: samples)
            DispatchQueue.main.async { self.onLevel?(self.isPlaying ? level : 0) }
        }
        self.engine = engine
        self.player = player
        self.format = format
        observer = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in
            // The route changed and the engine stopped: what was scheduled is gone.
            self?.stop()
        }
        return start(engine, player)
    }

    private func start(_ engine: AVAudioEngine, _ player: AVAudioPlayerNode) -> Bool {
        if !engine.isRunning {
            engine.prepare()
            do {
                try engine.start()
            } catch {
                return false
            }
        }
        if !player.isPlaying { player.play() }
        return true
    }

    private func schedule(_ samples: [Float], format: AVAudioFormat) {
        guard !samples.isEmpty, let engine = engine, let player = player, start(engine, player),
              let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(samples.count)),
              let channels = buffer.floatChannelData else { return }
        buffer.frameLength = AVAudioFrameCount(samples.count)
        let destination = channels[0]
        for index in 0..<samples.count {
            destination[index] = samples[index]
        }
        let mine = generation
        pending += 1
        expectedEnd = max(expectedEnd, Date()).addingTimeInterval(Double(samples.count) / format.sampleRate)
        player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
            guard let self = self else { return }
            DispatchQueue.main.async { self.played(mine) }
        }
        setPlaying(true)
        // If the player never reports the end (the audio route changed under
        // it), do not stay "speaking" for ever.
        let wait = expectedEnd.timeIntervalSinceNow + 1
        DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in
            guard let self = self, mine == self.generation, self.pending > 0 else { return }
            if Date() >= self.expectedEnd.addingTimeInterval(0.9) { self.stop() }
        }
    }

    private func played(_ scheduledIn: Int) {
        guard scheduledIn == generation, pending > 0 else { return }
        pending -= 1
        if pending == 0, !open { setPlaying(false) }
    }

    private func setPlaying(_ value: Bool) {
        guard value != isPlaying else { return }
        isPlaying = value
        onPlayingChanged?(value)
        guard !value else { return }
        onLevel?(0)
        // Nothing to play: let the audio hardware rest until there is.
        let mine = generation
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
            guard let self = self, !self.isPlaying, !self.open, mine == self.generation else { return }
            self.engine?.pause()
        }
    }
}
#endif
