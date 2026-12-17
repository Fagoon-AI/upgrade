import XCTest
@testable import UpgradeKit

final class VoiceSessionTests: XCTestCase {
    private typealias Effect = VoiceSession.Effect

    private let hears = SpeechInfo(stt: true, tts: true, wake: true)
    private let start: Effect = .send(.listenStart(rate: 16000))
    private let stop: Effect = .send(.listenStop)
    private let wake: Effect = .send(.wake)

    private func connected(wakeWord: Bool = false, speech: SpeechInfo? = nil, version: Int = 2,
                           micAllowed: Bool = true) -> VoiceSession {
        var voice = VoiceSession(wakeWordOnPhone: wakeWord)
        _ = voice.ready(speech: speech ?? hears, listening: .off, version: version, micAllowed: micAllowed)
        return voice
    }

    private func standby(_ source: String = "viewer") -> Listening { Listening(mode: .standby, source: source) }
    private func awake(_ source: String = "viewer") -> Listening { Listening(mode: .awake, source: source) }

    // MARK: Tap to talk

    func testATapStartsListeningAndWakesTheAssistant() {
        var voice = connected()
        XCTAssertEqual(voice.tap(speaking: false), [.stopPlayback, .startMic, start, wake, .startWakeTimer])
        XCTAssertEqual(voice.mode, .handsFree)
        XCTAssertTrue(voice.micOn)
        // "listen.start" is answered with "standby" before "wake" is answered
        // with "awake": the microphone must stay open through the first.
        XCTAssertEqual(voice.heard(standby()), [])
        XCTAssertEqual(voice.heard(awake()), [.cue])
        XCTAssertEqual(voice.mode, .handsFree)
        XCTAssertFalse(voice.awaitingAwake)
    }

    func testTheMicrophoneClosesWhenTheBrainGoesBackToStandby() {
        var voice = connected()
        _ = voice.tap(speaking: false)
        _ = voice.heard(standby())
        _ = voice.heard(awake())
        XCTAssertEqual(voice.heard(standby()), [stop, .stopMic])
        XCTAssertEqual(voice.mode, .idle)
        XCTAssertFalse(voice.micOn)
        // The brain confirms with "off": nothing more to do.
        XCTAssertEqual(voice.heard(.off), [])
    }

    func testWithTheWakeWordThePhoneKeepsListening() {
        var voice = connected(wakeWord: true)
        XCTAssertEqual(voice.mode, .handsFree)
        _ = voice.heard(standby())
        XCTAssertEqual(voice.heard(awake()), [.cue])
        XCTAssertEqual(voice.heard(standby()), [])
        XCTAssertEqual(voice.mode, .handsFree)
        // A tap while it waits for the wake word wakes it without the word.
        XCTAssertEqual(voice.tap(speaking: false), [.stopPlayback, wake, .startWakeTimer])
    }

    func testConnectingWithTheWakeWordOnStartsListeningAtOnce() {
        var voice = VoiceSession(wakeWordOnPhone: true)
        XCTAssertEqual(voice.ready(speech: hears, listening: .off, version: 2, micAllowed: true), [.startMic, start])
        XCTAssertEqual(voice.mode, .handsFree)
    }

    func testConnectingNeverAsksForTheMicrophone() {
        var voice = VoiceSession(wakeWordOnPhone: true)
        XCTAssertEqual(voice.ready(speech: hears, listening: .off, version: 2, micAllowed: false), [])
        XCTAssertEqual(voice.mode, .idle)
    }

    func testTheWakeWordNeedsABrainThatKnowsIt() {
        var noWake = VoiceSession(wakeWordOnPhone: true)
        XCTAssertEqual(noWake.ready(speech: SpeechInfo(stt: true, tts: true, wake: false), listening: .off,
                                    version: 2, micAllowed: true), [])
        // Without the wake word a tap still works; the microphone closes after.
        _ = noWake.tap(speaking: false)
        _ = noWake.heard(awake())
        XCTAssertEqual(noWake.heard(standby()), [stop, .stopMic])
    }

    func testASecondTapWhileListeningMeansNeverMind() {
        var voice = connected()
        _ = voice.tap(speaking: false)
        _ = voice.heard(awake())
        XCTAssertEqual(voice.tap(speaking: false), [stop, .stopMic])
        XCTAssertEqual(voice.mode, .idle)

        var keeps = connected(wakeWord: true)
        _ = keeps.heard(awake())
        XCTAssertEqual(keeps.tap(speaking: false), [stop, start])
        XCTAssertEqual(keeps.mode, .handsFree)
    }

    func testATapWhileTheAssistantSpeaksCutsItShort() {
        var voice = connected()
        _ = voice.tap(speaking: false)
        _ = voice.heard(awake())
        XCTAssertEqual(voice.tap(speaking: true), [.stopPlayback, wake])
        XCTAssertEqual(voice.mode, .handsFree)
        // Nothing to wait for, so no timer will close the microphone.
        XCTAssertEqual(voice.wakeTimedOut(), [])
        XCTAssertEqual(voice.mode, .handsFree)
    }

    func testABrainThatNeverAnswersATapIsGivenUpOn() {
        var voice = connected()
        _ = voice.tap(speaking: false)
        XCTAssertEqual(voice.wakeTimedOut(), [stop, .stopMic, .notice(.noAnswer)])
        XCTAssertEqual(voice.mode, .idle)
        // A late timer does nothing.
        XCTAssertEqual(voice.wakeTimedOut(), [])
    }

    func testTheTimerDoesNothingOnceTheAssistantIsAwake() {
        var voice = connected()
        _ = voice.tap(speaking: false)
        _ = voice.heard(awake())
        XCTAssertEqual(voice.wakeTimedOut(), [])
        XCTAssertEqual(voice.mode, .handsFree)
    }

    func testTheComputerTakingOverClosesThePhonesMicrophone() {
        var voice = connected(wakeWord: true)
        XCTAssertEqual(voice.heard(standby("computer")), [.stopMic])
        XCTAssertEqual(voice.mode, .idle)
    }

    func testListeningElsewhereDoesNotOpenThisPhonesMicrophone() {
        var voice = connected()
        XCTAssertEqual(voice.heard(standby("computer")), [])
        XCTAssertEqual(voice.heard(awake("computer")), [])
        XCTAssertEqual(voice.mode, .idle)
    }

    func testWithoutSpeechToTextATapOnlyExplains() {
        var voice = connected(speech: SpeechInfo(stt: false, tts: true, wake: false))
        XCTAssertEqual(voice.tap(speaking: false), [.notice(.speechUnavailable)])
        XCTAssertEqual(voice.pressBegan(), [.notice(.speechUnavailable)])
        XCTAssertEqual(voice.mode, .idle)
    }

    func testAnOlderBrainOnlyDoesPushToTalk() {
        var voice = connected(wakeWord: true, version: 1)
        XCTAssertEqual(voice.mode, .idle)
        XCTAssertEqual(voice.tap(speaking: false), [.notice(.holdToTalk)])
        XCTAssertEqual(voice.pressBegan(), [.stopPlayback, .startMic, .send(.audioStart(rate: 16000))])
    }

    func testNothingHappensWithoutAConnection() {
        var voice = VoiceSession()
        XCTAssertEqual(voice.tap(speaking: false), [])
        XCTAssertEqual(voice.pressBegan(), [])
        XCTAssertEqual(voice.pressEnded(heldFor: 1), [])
        XCTAssertEqual(voice.setWakeWord(true, micAllowed: true), [])
        XCTAssertTrue(voice.wakeWordOnPhone)
    }

    // MARK: Push to talk

    func testHoldToTalk() {
        var voice = connected()
        XCTAssertEqual(voice.pressBegan(), [.stopPlayback, .startMic, .send(.audioStart(rate: 16000))])
        XCTAssertEqual(voice.mode, .pushToTalk)
        XCTAssertEqual(voice.pressBegan(), [])
        XCTAssertEqual(voice.tap(speaking: false), [])
        XCTAssertEqual(voice.pressEnded(heldFor: 2.5), [.drainMic, .send(.audioEnd), .stopMic])
        XCTAssertEqual(voice.mode, .idle)
        XCTAssertEqual(voice.pressEnded(heldFor: 2.5), [])
    }

    func testAPressTooShortToBeARequestIsDropped() {
        var voice = connected()
        _ = voice.pressBegan()
        XCTAssertEqual(voice.pressEnded(heldFor: 0.1), [.drainMic, .send(.audioCancel), .stopMic])
    }

    func testHoldingWhileHandsFreeSwitchesAndSwitchesBack() {
        var voice = connected(wakeWord: true)
        XCTAssertEqual(voice.pressBegan(), [.stopPlayback, stop, .send(.audioStart(rate: 16000))])
        XCTAssertEqual(voice.mode, .pushToTalk)
        // What the brain says about hands-free listening meanwhile changes nothing.
        XCTAssertEqual(voice.heard(.off), [])
        XCTAssertEqual(voice.pressEnded(heldFor: 1), [.drainMic, .send(.audioEnd), start])
        XCTAssertEqual(voice.mode, .handsFree)
    }

    func testHoldingAfterATapEndsWithTheMicrophoneClosed() {
        var voice = connected()
        _ = voice.tap(speaking: false)
        _ = voice.heard(awake())
        XCTAssertEqual(voice.pressBegan(), [.stopPlayback, stop, .send(.audioStart(rate: 16000))])
        XCTAssertEqual(voice.pressEnded(heldFor: 1), [.drainMic, .send(.audioEnd), .stopMic])
        XCTAssertEqual(voice.mode, .idle)
    }

    // MARK: Things going wrong

    func testLosingTheConnectionClosesTheMicrophone() {
        var voice = connected()
        _ = voice.tap(speaking: false)
        XCTAssertEqual(voice.disconnected(), [.stopMic])
        XCTAssertEqual(voice.mode, .idle)
        XCTAssertEqual(voice.disconnected(), [])
        XCTAssertEqual(voice.tap(speaking: false), [])
    }

    func testAMicrophoneThatWillNotOpenIsToldToTheBrain() {
        var handsFree = connected()
        _ = handsFree.tap(speaking: false)
        XCTAssertEqual(handsFree.micFailed(), [stop])
        XCTAssertEqual(handsFree.mode, .idle)

        var talking = connected()
        _ = talking.pressBegan()
        XCTAssertEqual(talking.micFailed(), [.send(.audioCancel)])
        XCTAssertEqual(talking.pressEnded(heldFor: 1), [])

        var idle = connected()
        XCTAssertEqual(idle.micFailed(), [])
    }

    // MARK: The wake word switch

    func testSwitchingTheWakeWordOnStartsListening() {
        var voice = connected()
        XCTAssertEqual(voice.setWakeWord(true, micAllowed: true), [.startMic, start])
        XCTAssertEqual(voice.mode, .handsFree)
        XCTAssertEqual(voice.setWakeWord(true, micAllowed: true), [])
    }

    func testSwitchingTheWakeWordOnWithoutTheMicrophoneWaits() {
        var voice = connected()
        XCTAssertEqual(voice.setWakeWord(true, micAllowed: false), [])
        XCTAssertEqual(voice.mode, .idle)
        XCTAssertTrue(voice.wakeWordOnPhone)
    }

    func testSwitchingTheWakeWordOffStopsListening() {
        var voice = connected(wakeWord: true)
        _ = voice.heard(standby())
        XCTAssertEqual(voice.setWakeWord(false, micAllowed: true), [stop, .stopMic])
        XCTAssertEqual(voice.mode, .idle)
    }

    func testSwitchingTheWakeWordOffMidRequestLetsItFinish() {
        var voice = connected(wakeWord: true)
        _ = voice.heard(awake())
        XCTAssertEqual(voice.setWakeWord(false, micAllowed: true), [])
        XCTAssertEqual(voice.mode, .handsFree)
        XCTAssertEqual(voice.heard(standby()), [stop, .stopMic])
        XCTAssertEqual(voice.mode, .idle)
    }

    func testAFollowUpDoesNotSoundTheCueTwice() {
        var voice = connected(wakeWord: true)
        XCTAssertEqual(voice.heard(awake()), [.cue])
        XCTAssertEqual(voice.heard(awake()), [])
        _ = voice.heard(standby())
        XCTAssertEqual(voice.heard(awake()), [.cue])
    }

    func testReconnectingStartsClean() {
        var voice = connected()
        _ = voice.pressBegan()
        _ = voice.disconnected()
        XCTAssertEqual(voice.ready(speech: hears, listening: .off, version: 2, micAllowed: true), [])
        XCTAssertEqual(voice.mode, .idle)
        XCTAssertFalse(voice.awaitingAwake)
    }
}
