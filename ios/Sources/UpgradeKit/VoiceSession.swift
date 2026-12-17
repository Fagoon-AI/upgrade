import Foundation

/// When the phone's microphone is on, and what it tells the brain about it.
///
/// There are two ways to talk:
///
/// - hands-free: tap the orb. The phone sends "listen.start" and "wake" and
///   streams the microphone; the brain hears when the speaker stops. When the
///   brain goes back to "standby" the phone closes the microphone, unless the
///   wake word is on for this phone, in which case it keeps streaming.
/// - push-to-talk: press and hold. "audio.start", the audio, "audio.end".
///
/// This type decides; it does nothing itself. Each input returns the effects
/// to carry out, in order.
public struct VoiceSession: Equatable {
    public enum Mode: Equatable {
        case idle
        /// The microphone streams to the brain's hands-free listening.
        case handsFree
        /// The microphone records one request while the orb is held.
        case pushToTalk
    }

    public enum Notice: Equatable {
        /// The brain has no speech-to-text installed.
        case speechUnavailable
        /// The brain did not start listening after a tap.
        case noAnswer
        /// The brain is too old for hands-free listening: hold the orb instead.
        case holdToTalk
    }

    public enum Effect: Equatable {
        /// Open the microphone and send its audio as binary frames.
        case startMic
        /// Close the microphone. Audio not yet sent is dropped.
        case stopMic
        /// Send every frame recorded so far, the last short one included.
        case drainMic
        case send(ClientMessage)
        /// Cut the assistant's speech short on this phone.
        case stopPlayback
        /// Call `wakeTimedOut()` in `VoiceSession.wakeTimeout` seconds.
        case startWakeTimer
        /// The assistant started listening: a short sound and a tap.
        case cue
        case notice(Notice)
    }

    /// How long the brain has to answer a tap with "awake".
    public static let wakeTimeout: Double = 6
    /// A press shorter than this is not a request.
    public static let shortestTalk: Double = 0.3

    public private(set) var mode: Mode = .idle
    /// A tap was sent and the brain has not said "awake" yet.
    public private(set) var awaitingAwake = false
    /// Go back to hands-free listening when the push-to-talk press ends.
    public private(set) var resumeHandsFree = false
    /// The last "listening" the brain reported.
    public private(set) var listening: Listening = .off
    /// The brain can hear: it has speech-to-text.
    public private(set) var canHear = false
    /// The wake word works on the brain.
    public private(set) var wakeWorks = false
    /// The brain knows "listen.start" and "wake" (protocol version 2).
    public private(set) var handsFreeSupported = false
    public private(set) var connected = false
    /// The user's choice for this phone: keep listening for the wake word.
    public private(set) var wakeWordOnPhone: Bool

    public init(wakeWordOnPhone: Bool = false) {
        self.wakeWordOnPhone = wakeWordOnPhone
    }

    /// The microphone should be open.
    public var micOn: Bool { mode != .idle }

    /// The phone stays in hands-free listening between requests.
    private var keepsListening: Bool { wakeWordOnPhone && wakeWorks }

    private var rate: Int { LiveProtocol.micRate }

    // MARK: Inputs

    /// "ready" arrived on a new connection.
    /// - Parameter micAllowed: the user has already allowed the microphone
    ///   (the app does not ask for it just because it connected).
    public mutating func ready(speech: SpeechInfo, listening: Listening, version: Int, micAllowed: Bool) -> [Effect] {
        connected = true
        canHear = speech.stt
        handsFreeSupported = version >= 2
        wakeWorks = speech.wake && handsFreeSupported
        self.listening = listening
        mode = .idle
        awaitingAwake = false
        resumeHandsFree = false
        guard keepsListening, canHear, micAllowed else { return [] }
        mode = .handsFree
        return [.startMic, .send(.listenStart(rate: rate))]
    }

    /// The connection went away.
    public mutating func disconnected() -> [Effect] {
        let wasOn = micOn
        connected = false
        mode = .idle
        awaitingAwake = false
        resumeHandsFree = false
        listening = .off
        return wasOn ? [.stopMic] : []
    }

    /// The orb was tapped.
    /// - Parameter speaking: the assistant is speaking on this phone right now.
    public mutating func tap(speaking: Bool) -> [Effect] {
        guard connected else { return [] }
        guard canHear else { return [.notice(.speechUnavailable)] }
        guard handsFreeSupported else { return [.notice(.holdToTalk)] }
        switch mode {
        case .pushToTalk:
            return []
        case .idle:
            mode = .handsFree
            awaitingAwake = true
            return [.stopPlayback, .startMic, .send(.listenStart(rate: rate)), .send(.wake), .startWakeTimer]
        case .handsFree:
            if listening.mode == .awake, !awaitingAwake {
                // Already listening. While the assistant talks, a tap cuts it
                // short; otherwise a second tap means "never mind".
                return speaking ? [.stopPlayback, .send(.wake)] : stopListening()
            }
            awaitingAwake = true
            return [.stopPlayback, .send(.wake), .startWakeTimer]
        }
    }

    /// The orb is being held.
    public mutating func pressBegan() -> [Effect] {
        guard connected else { return [] }
        guard canHear else { return [.notice(.speechUnavailable)] }
        switch mode {
        case .pushToTalk:
            return []
        case .idle:
            mode = .pushToTalk
            resumeHandsFree = false
            return [.stopPlayback, .startMic, .send(.audioStart(rate: rate))]
        case .handsFree:
            mode = .pushToTalk
            resumeHandsFree = keepsListening
            awaitingAwake = false
            return [.stopPlayback, .send(.listenStop), .send(.audioStart(rate: rate))]
        }
    }

    /// The orb was let go.
    public mutating func pressEnded(heldFor seconds: Double) -> [Effect] {
        guard mode == .pushToTalk else { return [] }
        let finish: ClientMessage = seconds < VoiceSession.shortestTalk ? .audioCancel : .audioEnd
        if resumeHandsFree, connected {
            resumeHandsFree = false
            mode = .handsFree
            return [.drainMic, .send(finish), .send(.listenStart(rate: rate))]
        }
        resumeHandsFree = false
        mode = .idle
        return [.drainMic, .send(finish), .stopMic]
    }

    /// The brain reported where hands-free listening stands.
    public mutating func heard(_ value: Listening) -> [Effect] {
        let before = listening
        listening = value
        guard mode == .handsFree else { return [] }
        if value.mode == .off || value.source == "computer" {
            // It stopped, or the computer took over: this phone is not the one
            // listening any more. Nothing to tell the brain.
            mode = .idle
            awaitingAwake = false
            return [.stopMic]
        }
        switch value.mode {
        case .awake:
            let wasWaiting = awaitingAwake
            awaitingAwake = false
            return wasWaiting || before.mode != .awake ? [.cue] : []
        case .standby:
            // "standby" also arrives between "listen.start" and "wake".
            if awaitingAwake || keepsListening { return [] }
            mode = .idle
            return [.send(.listenStop), .stopMic]
        case .off:
            return []
        }
    }

    /// The brain did not answer a tap in time.
    public mutating func wakeTimedOut() -> [Effect] {
        guard mode == .handsFree, awaitingAwake else { return [] }
        awaitingAwake = false
        if listening.mode == .awake { return [] }
        if keepsListening { return [.notice(.noAnswer)] }
        mode = .idle
        return [.send(.listenStop), .stopMic, .notice(.noAnswer)]
    }

    /// The microphone could not be opened, or stopped working.
    public mutating func micFailed() -> [Effect] {
        let was = mode
        mode = .idle
        awaitingAwake = false
        resumeHandsFree = false
        guard connected else { return [] }
        switch was {
        case .idle: return []
        case .handsFree: return [.send(.listenStop)]
        case .pushToTalk: return [.send(.audioCancel)]
        }
    }

    /// The user switched the wake word for this phone on or off.
    /// - Parameter micAllowed: the user has allowed the microphone.
    public mutating func setWakeWord(_ on: Bool, micAllowed: Bool) -> [Effect] {
        wakeWordOnPhone = on
        guard connected else { return [] }
        if on {
            guard mode == .idle, keepsListening, canHear, micAllowed else { return [] }
            mode = .handsFree
            return [.startMic, .send(.listenStart(rate: rate))]
        }
        // Off: finish a request that is being taken, otherwise stop now.
        guard mode == .handsFree, !awaitingAwake, listening.mode != .awake else { return [] }
        return stopListening()
    }

    private mutating func stopListening() -> [Effect] {
        awaitingAwake = false
        if keepsListening {
            // Back to waiting for the wake word: a new "listen.start" does that.
            return [.send(.listenStop), .send(.listenStart(rate: rate))]
        }
        mode = .idle
        return [.send(.listenStop), .stopMic]
    }
}
