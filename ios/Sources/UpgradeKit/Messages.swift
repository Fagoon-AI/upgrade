import Foundation

// The Live protocol, as a phone uses it: a "viewer" on the WebSocket at
// /api/v1/live/session. The contract is src/services/live/protocol.py in the
// backend. Text frames are JSON objects with a "type"; binary frames are
// audio (PCM, 16-bit signed little-endian, mono).

public enum LiveProtocol {
    /// The protocol version this app was written against.
    public static let version = 2
    /// The sample rate of the microphone audio the brain expects.
    public static let micRate = 16000
    /// A "confirm" nobody answers counts as "no" after this many seconds.
    public static let confirmTimeout: Double = 60
    /// WebSocket close codes the brain uses.
    public static let closeUnauthenticated = 4401
    public static let closeForbidden = 4403
}

// MARK: - What the brain reports

public enum AssistantStatus: String, Equatable {
    case idle, listening, thinking, acting, speaking, waiting
}

public enum ListeningMode: String, Equatable {
    case off, standby, awake
}

/// Where hands-free listening stands. `source` is who is listening:
/// "computer", "viewer" or "".
public struct Listening: Equatable {
    public var mode: ListeningMode
    public var source: String

    public init(mode: ListeningMode = .off, source: String = "") {
        self.mode = mode
        self.source = source
    }

    public static let off = Listening()
}

public struct ComputerInfo: Equatable {
    public var connected: Bool
    public var name: String

    public init(connected: Bool = false, name: String = "") {
        self.connected = connected
        self.name = name
    }
}

public struct ModelInfo: Equatable {
    public var provider: String
    public var name: String

    public init(provider: String, name: String) {
        self.provider = provider
        self.name = name
    }
}

public struct SpeechInfo: Equatable {
    /// The brain can turn speech into text.
    public var stt: Bool
    /// The brain can speak.
    public var tts: Bool
    /// The wake word works there.
    public var wake: Bool

    public init(stt: Bool = false, tts: Bool = false, wake: Bool = false) {
        self.stt = stt
        self.tts = tts
        self.wake = wake
    }
}

/// The settings a viewer can change, each optional: only the fields that are
/// present are meant.
public struct SettingsPatch: Equatable {
    public var model: ModelInfo?
    public var speak: Bool?
    public var confirmations: Bool?

    public init(model: ModelInfo? = nil, speak: Bool? = nil, confirmations: Bool? = nil) {
        self.model = model
        self.speak = speak
        self.confirmations = confirmations
    }

    public var isEmpty: Bool { model == nil && speak == nil && confirmations == nil }
}

/// Who the assistant is. Every field is optional here: a patch names only what
/// changes.
public struct ProfilePatch: Equatable {
    public var assistant: String?
    public var user: String?
    public var persona: String?
    public var voice: String?
    public var wake: Bool?
    public var greeting: Bool?
    public var onboarded: Bool?

    public init(assistant: String? = nil, user: String? = nil, persona: String? = nil, voice: String? = nil,
                wake: Bool? = nil, greeting: Bool? = nil, onboarded: Bool? = nil) {
        self.assistant = assistant
        self.user = user
        self.persona = persona
        self.voice = voice
        self.wake = wake
        self.greeting = greeting
        self.onboarded = onboarded
    }

    public var isEmpty: Bool {
        assistant == nil && user == nil && persona == nil && voice == nil
            && wake == nil && greeting == nil && onboarded == nil
    }
}

public enum StepState: String, Equatable {
    case running, done, failed, denied, declined
}

public struct Step: Equatable {
    public var n: Int
    public var command: String
    public var state: StepState
    public var detail: String
    /// What a tool step is doing, in plain words ("Building the workflow").
    /// Shown in place of the command when the brain sends it.
    public var label: String?

    public init(n: Int, command: String, state: StepState, detail: String = "", label: String? = nil) {
        self.n = n
        self.command = command
        self.state = state
        self.detail = detail
        self.label = label
    }

    /// The line to show for this step.
    public var title: String {
        if let label = label, !label.isEmpty { return label }
        return command
    }
}

public struct Confirmation: Equatable, Identifiable {
    public var id: String
    public var command: String
    public var reason: String

    public init(id: String, command: String, reason: String = "") {
        self.id = id
        self.command = command
        self.reason = reason
    }
}

public struct Say: Equatable {
    public var text: String
    /// The sample rate of the audio that follows.
    public var rate: Int
    /// Audio follows as binary frames, then "say.end".
    public var audio: Bool

    public init(text: String, rate: Int = LiveProtocol.micRate, audio: Bool = false) {
        self.text = text
        self.rate = rate
        self.audio = audio
    }
}

public enum TranscriptSource: String, Equatable {
    case voice, text
}

public struct Ready: Equatable {
    public var session: String
    public var version: Int
    public var speech: SpeechInfo
    public var computer: ComputerInfo
    public var model: ModelInfo?
    public var settings: SettingsPatch
    public var profile: ProfilePatch
    public var listening: Listening

    public init(session: String = "", version: Int = 0, speech: SpeechInfo = SpeechInfo(),
                computer: ComputerInfo = ComputerInfo(), model: ModelInfo? = nil,
                settings: SettingsPatch = SettingsPatch(), profile: ProfilePatch = ProfilePatch(),
                listening: Listening = .off) {
        self.session = session
        self.version = version
        self.speech = speech
        self.computer = computer
        self.model = model
        self.settings = settings
        self.profile = profile
        self.listening = listening
    }
}

/// A message from the brain.
public enum ServerEvent: Equatable {
    case ready(Ready)
    case computer(ComputerInfo)
    case status(AssistantStatus)
    case listening(Listening)
    case transcript(text: String, source: TranscriptSource)
    case step(Step)
    case confirm(Confirmation)
    case say(Say)
    case sayEnd
    /// A page of the web app to show. A phone has no such page: ignored.
    case navigate(path: String)
    case profile(ProfilePatch)
    case settings(SettingsPatch)
    case done(ok: Bool, summary: String)
    case error(message: String)
    /// A message type this app does not know (a newer brain). Ignored.
    case unknown(type: String)
}

extension ServerEvent {
    /// Reads one text frame. Nil when it is not a JSON object with a "type".
    public static func decode(_ text: String) -> ServerEvent? {
        guard let json = JSONValue.parse(text) else { return nil }
        return decode(json)
    }

    public static func decode(_ json: JSONValue) -> ServerEvent? {
        guard json.objectValue != nil, let type = json["type"]?.stringValue else { return nil }
        switch type {
        case "ready":
            return .ready(Ready(
                session: json["session"]?.looseString ?? "",
                version: json["version"]?.intValue ?? 1,
                speech: speech(json["speech"]),
                computer: computer(json["computer"]),
                model: model(json["model"]),
                settings: settings(json["settings"]),
                profile: profile(json["profile"]),
                listening: listening(json["listening"])
            ))
        case "computer":
            return .computer(computer(json))
        case "status":
            guard let state = json["state"]?.stringValue.flatMap(AssistantStatus.init(rawValue:)) else {
                return .unknown(type: type)
            }
            return .status(state)
        case "listening":
            return .listening(listening(json))
        case "transcript":
            let source = json["source"]?.stringValue.flatMap(TranscriptSource.init(rawValue:)) ?? .text
            return .transcript(text: json["text"]?.stringValue ?? "", source: source)
        case "step":
            guard let n = json["n"]?.intValue,
                  let state = json["state"]?.stringValue.flatMap(StepState.init(rawValue:)) else {
                return .unknown(type: type)
            }
            let label = json["label"]?.stringValue ?? ""
            return .step(Step(n: n, command: json["command"]?.stringValue ?? "", state: state,
                              detail: json["detail"]?.stringValue ?? "", label: label.isEmpty ? nil : label))
        case "confirm":
            guard let id = json["id"]?.looseString else { return .unknown(type: type) }
            return .confirm(Confirmation(id: id, command: json["command"]?.stringValue ?? "",
                                         reason: json["reason"]?.stringValue ?? ""))
        case "say":
            let rate = json["rate"]?.intValue ?? LiveProtocol.micRate
            return .say(Say(text: json["text"]?.stringValue ?? "",
                            rate: rate > 0 ? rate : LiveProtocol.micRate,
                            audio: json["audio"]?.boolValue ?? false))
        case "say.end":
            return .sayEnd
        case "navigate":
            return .navigate(path: json["path"]?.stringValue ?? "")
        case "profile":
            return .profile(profile(json))
        case "settings":
            return .settings(settings(json))
        case "done":
            return .done(ok: json["ok"]?.boolValue ?? false, summary: json["summary"]?.stringValue ?? "")
        case "error":
            return .error(message: json["message"]?.stringValue ?? "")
        default:
            return .unknown(type: type)
        }
    }

    private static func speech(_ json: JSONValue?) -> SpeechInfo {
        SpeechInfo(stt: json?["stt"]?.boolValue ?? false,
                   tts: json?["tts"]?.boolValue ?? false,
                   wake: json?["wake"]?.boolValue ?? false)
    }

    private static func computer(_ json: JSONValue?) -> ComputerInfo {
        ComputerInfo(connected: json?["connected"]?.boolValue ?? false,
                     name: json?["name"]?.stringValue ?? "")
    }

    private static func model(_ json: JSONValue?) -> ModelInfo? {
        guard let name = json?["name"]?.stringValue, !name.isEmpty else { return nil }
        return ModelInfo(provider: json?["provider"]?.stringValue ?? "", name: name)
    }

    private static func listening(_ json: JSONValue?) -> Listening {
        Listening(mode: json?["mode"]?.stringValue.flatMap(ListeningMode.init(rawValue:)) ?? .off,
                  source: json?["source"]?.stringValue ?? "")
    }

    private static func settings(_ json: JSONValue?) -> SettingsPatch {
        SettingsPatch(model: model(json?["model"]),
                      speak: json?["speak"]?.boolValue,
                      confirmations: json?["confirmations"]?.boolValue)
    }

    private static func profile(_ json: JSONValue?) -> ProfilePatch {
        ProfilePatch(assistant: json?["assistant"]?.stringValue,
                     user: json?["user"]?.stringValue,
                     persona: json?["persona"]?.stringValue,
                     voice: json?["voice"]?.stringValue,
                     wake: json?["wake"]?.boolValue,
                     greeting: json?["greeting"]?.boolValue,
                     onboarded: json?["onboarded"]?.boolValue)
    }
}

// MARK: - What the phone sends

/// How the phone proves who it is in "hello".
public enum Credential: Equatable {
    /// The token a paired phone got from /api/v1/live/pair/claim.
    case device(String)
    /// A login token, for a hosted Upgrade.
    case token(String)
}

/// A message to the brain.
public enum ClientMessage: Equatable {
    case hello(credential: Credential, name: String)
    case text(String)
    case audioStart(rate: Int)
    case audioEnd
    case audioCancel
    case listenStart(rate: Int)
    case listenStop
    case wake
    case stop
    case confirmReply(id: String, ok: Bool)
    case settings(SettingsPatch)
    case profile(ProfilePatch)

    public var type: String {
        switch self {
        case .hello: return "hello"
        case .text: return "text"
        case .audioStart: return "audio.start"
        case .audioEnd: return "audio.end"
        case .audioCancel: return "audio.cancel"
        case .listenStart: return "listen.start"
        case .listenStop: return "listen.stop"
        case .wake: return "wake"
        case .stop: return "stop"
        case .confirmReply: return "confirm.reply"
        case .settings: return "settings"
        case .profile: return "profile"
        }
    }

    public var json: JSONValue {
        var fields: [String: JSONValue] = ["type": .string(type)]
        switch self {
        case .hello(let credential, let name):
            fields["role"] = .string("viewer")
            switch credential {
            case .device(let token): fields["device"] = .string(token)
            case .token(let token): fields["token"] = .string(token)
            }
            fields["name"] = .string(name)
            fields["platform"] = .string("ios")
            fields["capabilities"] = .array([.string("mic"), .string("speaker")])
        case .text(let text):
            fields["text"] = .string(text)
        case .audioStart(let rate), .listenStart(let rate):
            fields["rate"] = .int(rate)
        case .confirmReply(let id, let ok):
            fields["id"] = .string(id)
            fields["ok"] = .bool(ok)
        case .settings(let patch):
            if let model = patch.model {
                fields["model"] = .object(["provider": .string(model.provider), "name": .string(model.name)])
            }
            if let speak = patch.speak { fields["speak"] = .bool(speak) }
            if let confirmations = patch.confirmations { fields["confirmations"] = .bool(confirmations) }
        case .profile(let patch):
            if let value = patch.assistant { fields["assistant"] = .string(value) }
            if let value = patch.user { fields["user"] = .string(value) }
            if let value = patch.persona { fields["persona"] = .string(value) }
            if let value = patch.voice { fields["voice"] = .string(value) }
            if let value = patch.wake { fields["wake"] = .bool(value) }
            if let value = patch.greeting { fields["greeting"] = .bool(value) }
            if let value = patch.onboarded { fields["onboarded"] = .bool(value) }
        case .audioEnd, .audioCancel, .listenStop, .wake, .stop:
            break
        }
        return .object(fields)
    }

    /// The message as a text frame.
    public var text: String { json.text }
}
