import Foundation

/// One thing that happened while a request ran.
public enum LogItem: Equatable {
    case step(Step)
    case say(String)
    case error(String)
}

/// One request and what came of it.
public struct LiveRequest: Equatable, Identifiable {
    public struct Outcome: Equatable {
        public var ok: Bool
        public var summary: String

        public init(ok: Bool, summary: String) {
            self.ok = ok
            self.summary = summary
        }
    }

    public let id: Int
    /// What was asked, once the brain has understood it.
    public var text: String
    public var source: TranscriptSource?
    public var items: [LogItem]
    public var outcome: Outcome?

    public init(id: Int, text: String = "", source: TranscriptSource? = nil, items: [LogItem] = [],
                outcome: Outcome? = nil) {
        self.id = id
        self.text = text
        self.source = source
        self.items = items
        self.outcome = outcome
    }

    /// The last thing the assistant said in answer.
    public var answer: String? {
        for item in items.reversed() {
            if case .say(let text) = item { return text }
        }
        return nil
    }

    public var steps: [Step] {
        items.compactMap { item in
            if case .step(let step) = item { return step }
            return nil
        }
    }
}

/// The assistant's settings, with the brain's defaults.
public struct LiveSettings: Equatable {
    public var speak: Bool
    public var confirmations: Bool

    public init(speak: Bool = true, confirmations: Bool = true) {
        self.speak = speak
        self.confirmations = confirmations
    }

    public mutating func merge(_ patch: SettingsPatch) {
        if let speak = patch.speak { self.speak = speak }
        if let confirmations = patch.confirmations { self.confirmations = confirmations }
    }
}

/// Who the assistant is, with the brain's defaults.
public struct Profile: Equatable {
    public var assistant: String
    public var user: String
    public var persona: String
    public var voice: String
    public var wake: Bool
    public var greeting: Bool
    public var onboarded: Bool

    public init(assistant: String = "Upgrade", user: String = "", persona: String = "", voice: String = "",
                wake: Bool = true, greeting: Bool = true, onboarded: Bool = false) {
        self.assistant = assistant
        self.user = user
        self.persona = persona
        self.voice = voice
        self.wake = wake
        self.greeting = greeting
        self.onboarded = onboarded
    }

    public mutating func merge(_ patch: ProfilePatch) {
        if let value = patch.assistant, !value.isEmpty { assistant = value }
        if let value = patch.user { user = value }
        if let value = patch.persona { persona = value }
        if let value = patch.voice { voice = value }
        if let value = patch.wake { wake = value }
        if let value = patch.greeting { greeting = value }
        if let value = patch.onboarded { onboarded = value }
    }

    /// What the user says to wake the assistant.
    public var wakePhrase: String { "Hey \(assistant)" }
}

/// Everything the phone knows about the session, built from the brain's
/// messages. A plain value: `apply` is the only way it changes.
public struct LiveState: Equatable {
    public static let maxRequests = 50

    /// "ready" has arrived on this connection.
    public var isReady = false
    public var version = 0
    public var status: AssistantStatus = .idle
    public var listening: Listening = .off
    public var speech = SpeechInfo()
    public var computer = ComputerInfo()
    public var model: ModelInfo?
    public var settings = LiveSettings()
    public var profile = Profile()
    public var requests: [LiveRequest] = []
    /// A question waiting for the user's answer.
    public var confirmation: Confirmation?
    private var nextRequestID = 1

    public init() {}

    /// The request that is running, if any.
    public var current: LiveRequest? {
        guard let last = requests.last, last.outcome == nil else { return nil }
        return last
    }

    public var isBusy: Bool {
        status != .idle || confirmation != nil
    }

    public mutating func apply(_ event: ServerEvent) {
        switch event {
        case .ready(let ready):
            isReady = true
            version = ready.version
            speech = ready.speech
            computer = ready.computer
            if let model = ready.model { self.model = model }
            settings.merge(ready.settings)
            if let model = ready.settings.model, self.model == nil { self.model = model }
            profile.merge(ready.profile)
            listening = ready.listening
            status = .idle
            confirmation = nil

        case .computer(let info):
            computer = info

        case .status(let state):
            status = state
            // Somebody answered the question elsewhere, or it timed out.
            if state != .waiting { confirmation = nil }

        case .listening(let value):
            listening = value

        case .transcript(let text, let source):
            if let last = requests.last, last.outcome == nil, last.text.isEmpty, last.items.isEmpty {
                requests[requests.count - 1].text = text
                requests[requests.count - 1].source = source
            } else {
                append(LiveRequest(id: takeID(), text: text, source: source))
            }

        case .step(let step):
            updateCurrent { request in
                if let index = request.items.firstIndex(where: { item in
                    if case .step(let known) = item { return known.n == step.n }
                    return false
                }) {
                    request.items[index] = .step(step)
                } else {
                    request.items.append(.step(step))
                }
            }
            if let asked = confirmation, step.state != .running, step.command == asked.command {
                confirmation = nil
            }

        case .confirm(let question):
            confirmation = question

        case .say(let say):
            updateCurrent { $0.items.append(.say(say.text)) }

        case .sayEnd, .navigate, .unknown:
            break

        case .profile(let patch):
            profile.merge(patch)

        case .settings(let patch):
            settings.merge(patch)
            if let model = patch.model { self.model = model }

        case .done(let ok, let summary):
            confirmation = nil
            updateCurrent { $0.outcome = LiveRequest.Outcome(ok: ok, summary: summary) }

        case .error(let message):
            updateCurrent { $0.items.append(.error(message)) }
        }
    }

    /// The connection went away: nothing is running as far as the phone knows.
    public mutating func connectionLost() {
        isReady = false
        status = .idle
        listening = .off
        confirmation = nil
    }

    /// The user answered, or the question is too old to matter.
    public mutating func closeConfirmation() {
        confirmation = nil
    }

    /// Changes the running request, or starts one for whatever arrived.
    private mutating func updateCurrent(_ change: (inout LiveRequest) -> Void) {
        if requests.last == nil || requests.last?.outcome != nil {
            append(LiveRequest(id: takeID()))
        }
        change(&requests[requests.count - 1])
    }

    private mutating func append(_ request: LiveRequest) {
        requests.append(request)
        if requests.count > LiveState.maxRequests {
            requests.removeFirst(requests.count - LiveState.maxRequests)
        }
    }

    private mutating func takeID() -> Int {
        defer { nextRequestID += 1 }
        return nextRequestID
    }
}

/// How the orb looks.
public enum OrbMood: String, Equatable, CaseIterable {
    case off, standby, listening, thinking, acting, speaking, waiting

    /// - Parameters:
    ///   - connected: the session is open.
    ///   - micLive: this phone's microphone is on.
    ///   - playing: this phone is playing the assistant's speech.
    public static func from(connected: Bool, state: LiveState, micLive: Bool, pushToTalk: Bool,
                            playing: Bool) -> OrbMood {
        guard connected, state.isReady else { return .off }
        if state.confirmation != nil || state.status == .waiting { return .waiting }
        if pushToTalk { return .listening }
        if playing || state.status == .speaking { return .speaking }
        if state.status == .acting { return .acting }
        if state.status == .thinking { return .thinking }
        if state.status == .listening { return .listening }
        if micLive && state.listening.mode == .awake { return .listening }
        return .standby
    }
}
