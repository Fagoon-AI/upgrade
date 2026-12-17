import XCTest
@testable import UpgradeKit

final class MessagesTests: XCTestCase {
    // MARK: What the phone sends

    func testHelloForAPairedPhone() {
        let message = ClientMessage.hello(credential: .device("tok-123"), name: "Sam's iPhone")
        XCTAssertEqual(JSONValue.parse(message.text), .object([
            "type": .string("hello"),
            "role": .string("viewer"),
            "device": .string("tok-123"),
            "name": .string("Sam's iPhone"),
            "platform": .string("ios"),
            "capabilities": .array([.string("mic"), .string("speaker")]),
        ]))
    }

    func testHelloForAHostedUpgradeCarriesTheLoginToken() {
        let json = ClientMessage.hello(credential: .token("jwt"), name: "Phone").json
        XCTAssertEqual(json["token"], .string("jwt"))
        XCTAssertNil(json["device"])
        XCTAssertEqual(json["role"], .string("viewer"))
    }

    func testMessagesWithoutABody() {
        XCTAssertEqual(ClientMessage.audioEnd.text, #"{"type":"audio.end"}"#)
        XCTAssertEqual(ClientMessage.audioCancel.text, #"{"type":"audio.cancel"}"#)
        XCTAssertEqual(ClientMessage.listenStop.text, #"{"type":"listen.stop"}"#)
        XCTAssertEqual(ClientMessage.wake.text, #"{"type":"wake"}"#)
        XCTAssertEqual(ClientMessage.stop.text, #"{"type":"stop"}"#)
    }

    func testAudioMessagesCarryTheRateAsAWholeNumber() {
        XCTAssertEqual(ClientMessage.audioStart(rate: 16000).text, #"{"rate":16000,"type":"audio.start"}"#)
        XCTAssertEqual(ClientMessage.listenStart(rate: 16000).text, #"{"rate":16000,"type":"listen.start"}"#)
    }

    func testTextAndConfirmReply() {
        XCTAssertEqual(JSONValue.parse(ClientMessage.text("open \"notes\"").text),
                       .object(["type": .string("text"), "text": .string("open \"notes\"")]))
        XCTAssertEqual(ClientMessage.confirmReply(id: "c1", ok: true).text,
                       #"{"id":"c1","ok":true,"type":"confirm.reply"}"#)
    }

    func testSettingsAndProfileSendOnlyWhatChanges() {
        XCTAssertEqual(ClientMessage.settings(SettingsPatch(speak: false)).text,
                       #"{"speak":false,"type":"settings"}"#)
        XCTAssertEqual(ClientMessage.settings(SettingsPatch(confirmations: true)).text,
                       #"{"confirmations":true,"type":"settings"}"#)
        XCTAssertEqual(ClientMessage.profile(ProfilePatch(assistant: "Nova", user: "Sam")).text,
                       #"{"assistant":"Nova","type":"profile","user":"Sam"}"#)
    }

    // MARK: What the brain sends

    func testReady() {
        let text = """
        {"type": "ready", "session": "s-1", "version": 2,
         "speech": {"stt": true, "tts": true, "wake": false},
         "computer": {"connected": true, "name": "DESK"},
         "model": {"provider": "ollama", "name": "qwen2.5:1.5b"},
         "settings": {"model": {"provider": "ollama", "name": "qwen2.5:1.5b"}, "speak": false, "confirmations": true},
         "profile": {"assistant": "Nova", "user": "Sam", "wake": true, "onboarded": true},
         "listening": {"mode": "standby", "source": "computer"}}
        """
        guard case .ready(let ready)? = ServerEvent.decode(text) else { return XCTFail("not ready") }
        XCTAssertEqual(ready.session, "s-1")
        XCTAssertEqual(ready.version, 2)
        XCTAssertEqual(ready.speech, SpeechInfo(stt: true, tts: true, wake: false))
        XCTAssertEqual(ready.computer, ComputerInfo(connected: true, name: "DESK"))
        XCTAssertEqual(ready.model, ModelInfo(provider: "ollama", name: "qwen2.5:1.5b"))
        XCTAssertEqual(ready.settings.speak, false)
        XCTAssertEqual(ready.settings.confirmations, true)
        XCTAssertEqual(ready.profile.assistant, "Nova")
        XCTAssertEqual(ready.profile.user, "Sam")
        XCTAssertEqual(ready.profile.wake, true)
        XCTAssertNil(ready.profile.voice)
        XCTAssertEqual(ready.listening, Listening(mode: .standby, source: "computer"))
    }

    func testReadyFromAnOlderBrainHasDefaults() {
        guard case .ready(let ready)? = ServerEvent.decode(#"{"type":"ready","session":7}"#) else {
            return XCTFail("not ready")
        }
        XCTAssertEqual(ready.session, "7")
        XCTAssertEqual(ready.version, 1)
        XCTAssertEqual(ready.speech, SpeechInfo())
        XCTAssertNil(ready.model)
        XCTAssertTrue(ready.settings.isEmpty)
        XCTAssertTrue(ready.profile.isEmpty)
        XCTAssertEqual(ready.listening, .off)
    }

    func testSmallEvents() {
        XCTAssertEqual(ServerEvent.decode(#"{"type":"computer","connected":true,"name":"DESK"}"#),
                       .computer(ComputerInfo(connected: true, name: "DESK")))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"status","state":"thinking"}"#), .status(.thinking))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"listening","mode":"awake","source":"viewer"}"#),
                       .listening(Listening(mode: .awake, source: "viewer")))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"transcript","text":"open notepad","source":"voice"}"#),
                       .transcript(text: "open notepad", source: .voice))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"say.end"}"#), .sayEnd)
        XCTAssertEqual(ServerEvent.decode(#"{"type":"navigate","path":"/workflow/abc"}"#),
                       .navigate(path: "/workflow/abc"))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"done","ok":true,"summary":"Opened Notepad."}"#),
                       .done(ok: true, summary: "Opened Notepad."))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"error","message":"No computer is connected."}"#),
                       .error(message: "No computer is connected."))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"profile","assistant":"Nova"}"#),
                       .profile(ProfilePatch(assistant: "Nova")))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"settings","speak":false,"confirmations":true}"#),
                       .settings(SettingsPatch(speak: false, confirmations: true)))
    }

    func testAToolStepCarriesWhatItIsDoingInPlainWords() {
        let step = ServerEvent.decode(
            #"{"type":"step","n":1,"command":"tool create_workflow {}","state":"running","label":"Building the workflow"}"#)
        XCTAssertEqual(step, .step(Step(n: 1, command: "tool create_workflow {}", state: .running,
                                        label: "Building the workflow")))
        XCTAssertEqual(Step(n: 1, command: "tool x", state: .done, label: "Building the workflow").title,
                       "Building the workflow")
        // No label, or an empty one: the command is what there is to show.
        XCTAssertEqual(Step(n: 1, command: "press \"Save\"", state: .done).title, "press \"Save\"")
        XCTAssertEqual(ServerEvent.decode(#"{"type":"step","n":1,"command":"open notepad","state":"done","label":""}"#),
                       .step(Step(n: 1, command: "open notepad", state: .done)))
    }

    func testStepAndConfirm() {
        XCTAssertEqual(
            ServerEvent.decode(#"{"type":"step","n":2,"command":"press \"Save\"","state":"done","detail":""}"#),
            .step(Step(n: 2, command: "press \"Save\"", state: .done)))
        XCTAssertEqual(
            ServerEvent.decode(#"{"type":"confirm","id":"c1","command":"press \"Send\"","reason":"sends a message"}"#),
            .confirm(Confirmation(id: "c1", command: "press \"Send\"", reason: "sends a message")))
    }

    func testSay() {
        XCTAssertEqual(ServerEvent.decode(#"{"type":"say","text":"Done.","rate":22050,"audio":true}"#),
                       .say(Say(text: "Done.", rate: 22050, audio: true)))
        // No rate, or a nonsense one, means the microphone rate.
        XCTAssertEqual(ServerEvent.decode(#"{"type":"say","text":"Hi"}"#),
                       .say(Say(text: "Hi", rate: 16000, audio: false)))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"say","text":"Hi","rate":0,"audio":true}"#),
                       .say(Say(text: "Hi", rate: 16000, audio: true)))
        // A rate written as 22050.0 is still a whole number.
        XCTAssertEqual(ServerEvent.decode(#"{"type":"say","text":"Hi","rate":22050.0,"audio":true}"#),
                       .say(Say(text: "Hi", rate: 22050, audio: true)))
    }

    func testWhatCannotBeReadIsNotAnEvent() {
        XCTAssertNil(ServerEvent.decode("not json"))
        XCTAssertNil(ServerEvent.decode("[1, 2]"))
        XCTAssertNil(ServerEvent.decode(#"{"state":"idle"}"#))
        XCTAssertNil(ServerEvent.decode(#"{"type":5}"#))
    }

    func testANewerBrainsMessagesAreUnknownNotErrors() {
        XCTAssertEqual(ServerEvent.decode(#"{"type":"hologram","x":1}"#), .unknown(type: "hologram"))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"status","state":"dreaming"}"#), .unknown(type: "status"))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"step","command":"x","state":"done"}"#), .unknown(type: "step"))
        XCTAssertEqual(ServerEvent.decode(#"{"type":"listening","mode":"dozing"}"#), .listening(.off))
    }

    // MARK: JSON values

    func testJSONValueKeepsTypesApart() {
        let value = JSONValue.parse(#"{"a":true,"b":1,"c":1.5,"d":"x","e":null,"f":[1,"2"],"g":{"h":false}}"#)
        XCTAssertEqual(value?["a"], .bool(true))
        XCTAssertEqual(value?["b"], .int(1))
        XCTAssertEqual(value?["c"], .double(1.5))
        XCTAssertEqual(value?["d"], .string("x"))
        XCTAssertEqual(value?["e"], .null)
        XCTAssertEqual(value?["f"], .array([.int(1), .string("2")]))
        XCTAssertEqual(value?["g"]?["h"], .bool(false))
        // A number is not a yes or no, and the other way round.
        XCTAssertNil(value?["b"]?.boolValue)
        XCTAssertNil(value?["a"]?.intValue)
        XCTAssertEqual(value?["b"]?.doubleValue, 1)
        XCTAssertNil(value?["c"]?.intValue)
        XCTAssertEqual(value?["b"]?.looseString, "1")
    }

    func testJSONTextEscapesAndSortsKeys() {
        let value = JSONValue.object(["b": .string("line\nbreak \"q\""), "a": .int(1)])
        XCTAssertEqual(JSONValue.parse(value.text), value)
        XCTAssertTrue(value.text.hasPrefix(#"{"a":1,"b":"#))
    }
}
