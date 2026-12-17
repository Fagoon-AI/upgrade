import XCTest
@testable import UpgradeKit

final class LiveStateTests: XCTestCase {
    private func replay(_ messages: [String]) -> LiveState {
        var state = LiveState()
        for message in messages {
            guard let event = ServerEvent.decode(message) else {
                XCTFail("could not read \(message)")
                continue
            }
            state.apply(event)
        }
        return state
    }

    private let ready = """
    {"type":"ready","session":"s","version":2,"speech":{"stt":true,"tts":true,"wake":true},
     "computer":{"connected":true,"name":"DESK"},"model":{"provider":"ollama","name":"qwen2.5:1.5b"},
     "settings":{"speak":true,"confirmations":false},"profile":{"assistant":"Nova","user":"Sam"},
     "listening":{"mode":"off","source":""}}
    """

    func testReadyFillsTheState() {
        let state = replay([ready])
        XCTAssertTrue(state.isReady)
        XCTAssertEqual(state.version, 2)
        XCTAssertEqual(state.computer, ComputerInfo(connected: true, name: "DESK"))
        XCTAssertEqual(state.model, ModelInfo(provider: "ollama", name: "qwen2.5:1.5b"))
        XCTAssertEqual(state.settings, LiveSettings(speak: true, confirmations: false))
        XCTAssertEqual(state.profile.assistant, "Nova")
        XCTAssertEqual(state.profile.user, "Sam")
        XCTAssertEqual(state.profile.wakePhrase, "Hey Nova")
        XCTAssertFalse(state.isBusy)
    }

    func testAVoiceRequestFromStartToFinish() {
        let state = replay([
            ready,
            #"{"type":"status","state":"listening"}"#,
            #"{"type":"transcript","text":"open notepad and type hello","source":"voice"}"#,
            #"{"type":"status","state":"thinking"}"#,
            #"{"type":"status","state":"acting"}"#,
            #"{"type":"step","n":1,"command":"open notepad","state":"running","detail":""}"#,
            #"{"type":"step","n":1,"command":"open notepad","state":"done","detail":""}"#,
            #"{"type":"step","n":2,"command":"type \"hello\"","state":"done","detail":""}"#,
            #"{"type":"status","state":"speaking"}"#,
            #"{"type":"say","text":"Done. Notepad is open.","rate":22050,"audio":true}"#,
            #"{"type":"say.end"}"#,
            #"{"type":"done","ok":true,"summary":"Opened Notepad and typed hello."}"#,
            #"{"type":"status","state":"idle"}"#,
        ])
        XCTAssertEqual(state.requests.count, 1)
        let request = state.requests[0]
        XCTAssertEqual(request.text, "open notepad and type hello")
        XCTAssertEqual(request.source, .voice)
        XCTAssertEqual(request.steps.map(\.n), [1, 2])
        XCTAssertEqual(request.steps.map(\.state), [.done, .done])
        XCTAssertEqual(request.answer, "Done. Notepad is open.")
        XCTAssertEqual(request.outcome, LiveRequest.Outcome(ok: true, summary: "Opened Notepad and typed hello."))
        XCTAssertNil(state.current)
        XCTAssertEqual(state.status, .idle)
    }

    func testEachTranscriptStartsItsOwnRequest() {
        let state = replay([
            #"{"type":"transcript","text":"one","source":"text"}"#,
            #"{"type":"done","ok":true,"summary":""}"#,
            #"{"type":"transcript","text":"two","source":"text"}"#,
            #"{"type":"say","text":"Second answer"}"#,
        ])
        XCTAssertEqual(state.requests.map(\.text), ["one", "two"])
        XCTAssertEqual(state.requests.map(\.id), [1, 2])
        XCTAssertNil(state.requests[0].answer)
        XCTAssertEqual(state.requests[1].answer, "Second answer")
        XCTAssertEqual(state.current?.text, "two")
    }

    func testSomethingSaidWithNoRequestStillShows() {
        // A greeting, or an answer to something asked on the computer.
        let state = replay([#"{"type":"say","text":"Good morning, Sam."}"#])
        XCTAssertEqual(state.requests.count, 1)
        XCTAssertEqual(state.requests[0].text, "")
        XCTAssertEqual(state.requests[0].answer, "Good morning, Sam.")
    }

    func testATranscriptFillsARequestThatHasNothingYet() {
        var state = LiveState()
        state.apply(.transcript(text: "", source: .voice))
        state.apply(.transcript(text: "what time is it", source: .voice))
        XCTAssertEqual(state.requests.count, 1)
        XCTAssertEqual(state.requests[0].text, "what time is it")
    }

    func testAnErrorIsPartOfTheRequest() {
        let state = replay([
            #"{"type":"transcript","text":"open notepad","source":"text"}"#,
            #"{"type":"error","message":"No computer is connected."}"#,
            #"{"type":"done","ok":false,"summary":""}"#,
        ])
        XCTAssertEqual(state.requests[0].items, [.error("No computer is connected.")])
        XCTAssertEqual(state.requests[0].outcome?.ok, false)
    }

    func testAConfirmationStaysUntilItIsSettled() {
        var state = replay([
            #"{"type":"transcript","text":"send it","source":"voice"}"#,
            #"{"type":"status","state":"waiting"}"#,
            #"{"type":"confirm","id":"c1","command":"press \"Send\"","reason":"sends a message"}"#,
        ])
        XCTAssertEqual(state.confirmation?.id, "c1")
        XCTAssertTrue(state.isBusy)

        // Answered on the computer: the step it was about moves on.
        var answeredElsewhere = state
        answeredElsewhere.apply(.step(Step(n: 1, command: "press \"Send\"", state: .done)))
        XCTAssertNil(answeredElsewhere.confirmation)

        // Or the brain stops waiting.
        var movedOn = state
        movedOn.apply(.status(.acting))
        XCTAssertNil(movedOn.confirmation)

        // Or the request ends.
        state.apply(.done(ok: false, summary: ""))
        XCTAssertNil(state.confirmation)
    }

    func testARunningStepDoesNotSettleAConfirmation() {
        var state = LiveState()
        state.apply(.confirm(Confirmation(id: "c1", command: "press \"Send\"")))
        state.apply(.step(Step(n: 1, command: "press \"Send\"", state: .running)))
        XCTAssertNotNil(state.confirmation)
    }

    func testSettingsAndProfileChangesMerge() {
        var state = replay([ready])
        state.apply(.settings(SettingsPatch(speak: false)))
        XCTAssertEqual(state.settings, LiveSettings(speak: false, confirmations: false))
        state.apply(.settings(SettingsPatch(model: ModelInfo(provider: "anthropic", name: "big"))))
        XCTAssertEqual(state.model?.name, "big")
        state.apply(.profile(ProfilePatch(user: "Samira", wake: false)))
        XCTAssertEqual(state.profile.assistant, "Nova")
        XCTAssertEqual(state.profile.user, "Samira")
        XCTAssertFalse(state.profile.wake)
        // An empty name is not a name.
        state.apply(.profile(ProfilePatch(assistant: "")))
        XCTAssertEqual(state.profile.assistant, "Nova")
    }

    func testOnlyTheLastFiftyRequestsAreKept() {
        var state = LiveState()
        for index in 1...60 {
            state.apply(.transcript(text: "request \(index)", source: .text))
            state.apply(.done(ok: true, summary: ""))
        }
        XCTAssertEqual(state.requests.count, LiveState.maxRequests)
        XCTAssertEqual(state.requests.first?.text, "request 11")
        XCTAssertEqual(state.requests.last?.text, "request 60")
        XCTAssertEqual(Set(state.requests.map(\.id)).count, LiveState.maxRequests)
    }

    func testLosingTheConnectionClearsWhatWasRunning() {
        var state = replay([
            ready,
            #"{"type":"listening","mode":"awake","source":"viewer"}"#,
            #"{"type":"status","state":"waiting"}"#,
            #"{"type":"confirm","id":"c1","command":"x","reason":""}"#,
        ])
        state.connectionLost()
        XCTAssertFalse(state.isReady)
        XCTAssertEqual(state.status, .idle)
        XCTAssertEqual(state.listening, .off)
        XCTAssertNil(state.confirmation)
        // What was said and done is still there to read.
        XCTAssertEqual(state.profile.assistant, "Nova")
    }

    func testUnknownAndNavigateChangeNothing() {
        let before = replay([ready])
        var after = before
        after.apply(.unknown(type: "hologram"))
        after.apply(.navigate(path: "/workflow/abc"))
        after.apply(.sayEnd)
        XCTAssertEqual(before, after)
    }

    // MARK: The orb's mood

    func testOrbMood() {
        var state = replay([ready])
        func mood(connected: Bool = true, micLive: Bool = false, pushToTalk: Bool = false,
                  playing: Bool = false) -> OrbMood {
            OrbMood.from(connected: connected, state: state, micLive: micLive, pushToTalk: pushToTalk,
                         playing: playing)
        }
        XCTAssertEqual(mood(connected: false), .off)
        XCTAssertEqual(mood(), .standby)
        XCTAssertEqual(mood(pushToTalk: true), .listening)
        XCTAssertEqual(mood(playing: true), .speaking)

        state.apply(.listening(Listening(mode: .awake, source: "viewer")))
        XCTAssertEqual(mood(micLive: true), .listening)
        // Awake on the computer is not this phone listening.
        XCTAssertEqual(mood(micLive: false), .standby)

        state.apply(.status(.thinking))
        XCTAssertEqual(mood(micLive: true), .thinking)
        state.apply(.status(.acting))
        XCTAssertEqual(mood(), .acting)
        state.apply(.status(.speaking))
        XCTAssertEqual(mood(), .speaking)
        state.apply(.status(.waiting))
        XCTAssertEqual(mood(playing: true), .waiting)
        state.apply(.status(.idle))
        state.apply(.confirm(Confirmation(id: "c", command: "x")))
        XCTAssertEqual(mood(), .waiting)

        state.connectionLost()
        XCTAssertEqual(mood(), .off)
    }
}
