#if canImport(UIKit)
import Foundation
import SwiftUI
import UIKit
import UpgradeKit

/// The sound levels the orb draws. A plain object that the orb reads once a
/// frame; it is not published, so a change redraws nothing by itself.
final class LevelMeter {
    var mic: Double = 0
    var playback: Double = 0
}

/// A certificate fingerprint for the user to compare with the one on the
/// computer, when pairing by typing the address.
struct FingerprintCheck: Identifiable, Equatable {
    let id = UUID()
    let address: String
    let code: String
    let fingerprint: String
}

/// The app's state and everything it does. One object, on the main thread.
@MainActor
final class AppModel: ObservableObject {
    /// Where the connection to the chosen computer or server stands.
    enum Link: Equatable {
        case idle
        case connecting
        case online
        /// Lost, and being tried again. The text says what happened.
        case retrying(String)
        /// Lost, and not coming back until the user does something.
        case stopped(String)
    }

    @Published private(set) var connections: [SavedConnection] = []
    /// The connection in use. Nil shows the Connect screen.
    @Published private(set) var active: SavedConnection?
    @Published private(set) var link: Link = .idle
    @Published private(set) var live = LiveState()
    @Published private(set) var voice = VoiceSession()
    /// The assistant's speech is playing on this phone.
    @Published private(set) var playing = false
    /// A pairing or sign-in is running: what to say while it does.
    @Published private(set) var working: String?
    /// What went wrong with the last pairing or sign-in.
    @Published var problem: String?
    /// A fingerprint waiting for the user's yes.
    @Published var check: FingerprintCheck?
    /// A passing message on the Assistant screen.
    @Published private(set) var notice: String?

    let meter = LevelMeter()

    private let store = ConnectionStore()
    private let microphone = Microphone()
    private let speaker = Speaker()
    private var socket: LiveSocket?
    private var backoff = Backoff()
    /// Addresses still to try before waiting and starting over.
    private var addressQueue: [String] = []
    private var currentAddress: String?
    /// The user wants to be connected (as opposed to: left, or signed out).
    private var wantsLink = false
    private var inForeground = true
    /// A renewal of the login was tried since the last time "ready" arrived.
    private var renewedLogin = false
    /// A "say" with audio is arriving.
    private var speechOpen = false
    /// The user cut the current utterance short: drop the rest of it.
    private var speechMuted = false
    private var micFailedInRun = false
    private var holding = false
    private var touchDown = false
    private var touchTask: Task<Void, Never>?
    /// A touch on the orb that lasts this long is a hold, not a tap.
    private static let holdAfter: Double = 0.25
    private var pressStarted: Date?
    private var retryTask: Task<Void, Never>?
    private var readyTask: Task<Void, Never>?
    private var wakeTask: Task<Void, Never>?
    private var noticeTask: Task<Void, Never>?
    private var confirmTask: Task<Void, Never>?

    init() {
        connections = store.load()
        if let id = store.activeID, let saved = connections.first(where: { $0.id == id }) {
            active = saved
            voice = VoiceSession(wakeWordOnPhone: saved.listensForWakeWord)
            wantsLink = true
        }
        microphone.onFrames = { [weak self] frames in self?.micFrames(frames) }
        microphone.onLevel = { [weak self] level in self?.meter.mic = PCM.display(level: level) }
        microphone.onFailure = { [weak self] in self?.micStopped() }
        speaker.onPlayingChanged = { [weak self] value in self?.playing = value }
        speaker.onLevel = { [weak self] level in self?.meter.playback = PCM.display(level: level) }
    }

    // MARK: What the screens show

    var isOnline: Bool { link == .online }

    var mood: OrbMood {
        OrbMood.from(connected: isOnline, state: live, micLive: voice.micOn,
                     pushToTalk: voice.mode == .pushToTalk, playing: playing)
    }

    /// One line under the orb: what is happening, or what to do.
    var caption: String {
        switch link {
        case .idle: return ""
        case .connecting: return "Connecting…"
        case .retrying(let why): return why
        case .stopped(let why): return why
        case .online: break
        }
        let name = live.profile.assistant
        switch mood {
        case .off: return "Connecting…"
        case .waiting: return "\(name) needs your answer"
        case .listening: return voice.mode == .pushToTalk ? "Listening. Let go when you are done." : "Listening…"
        case .thinking: return "Thinking…"
        case .acting: return "Working on it…"
        case .speaking: return "Tap to interrupt"
        case .standby:
            if !live.speech.stt { return "Type a request below" }
            if voice.mode == .handsFree { return "Say \"\(live.profile.wakePhrase)\", or tap" }
            return "Tap to talk, or hold while you speak"
        }
    }

    // MARK: The app coming and going

    /// The app is on screen: connect, if a connection is chosen.
    func becameActive() {
        inForeground = true
        renewedLogin = false
        guard wantsLink, socket == nil else { return }
        backoff.reset()
        openLink()
    }

    /// The app left the screen: let go of the connection and the audio.
    func enteredBackground() {
        inForeground = false
        closeLink()
        speaker.shutDown()
        AudioSession.deactivate()
        if wantsLink { link = .connecting }
    }

    // MARK: Choosing a connection

    func connect(to connection: SavedConnection) {
        closeLink()
        active = connection
        store.activeID = connection.id
        live = LiveState()
        voice = VoiceSession(wakeWordOnPhone: connection.listensForWakeWord)
        wantsLink = true
        renewedLogin = false
        backoff.reset()
        openLink()
    }

    /// Back to the list of connections. The pairing is kept.
    func leave() {
        closeLink()
        wantsLink = false
        active = nil
        store.activeID = nil
        link = .idle
    }

    /// Unpairs or signs out: the secret is deleted from this phone.
    func forget(_ connection: SavedConnection) {
        if active?.id == connection.id { leave() }
        store.removeSecret(for: connection.id)
        if connection.kind == .hosted, let address = connection.addresses.first {
            API.forgetCookies(address: address)
        }
        connections.removeAll { $0.id == connection.id }
        store.save(connections)
    }

    /// The computer moved to another address on the network.
    func changeAddress(to text: String) -> Bool {
        guard var connection = active, let address = Address.normalise(text) else { return false }
        connection.addresses = [address] + connection.addresses.filter { $0 != address }
        connection.lastGoodAddress = nil
        update(connection)
        closeLink()
        backoff.reset()
        openLink()
        return true
    }

    // MARK: Pairing with a computer

    /// A pairing link arrived: scanned in the app, or opened by the Camera app.
    func open(url: URL) {
        pair(with: url.absoluteString)
    }

    func pair(with text: String) {
        switch PairingLink.parse(text) {
        case .success(let link):
            pair(link)
        case .failure(let failure):
            switch failure {
            case .notAPairingLink:
                problem = "That is not an Upgrade pairing code. On your computer, open Upgrade and choose to pair a phone."
            case .noAddress, .noCode, .badFingerprint:
                problem = "That pairing code is incomplete. Show a new one on your computer and scan again."
            }
        }
    }

    func pair(_ link: PairingLink) {
        guard working == nil else { return }
        working = "Pairing with your computer…"
        problem = nil
        let phone = UIDevice.current.name
        Task { [weak self] in
            var lastProblem = "Your computer did not answer."
            for address in link.addresses {
                do {
                    let claimed = try await API.claim(address: address, fingerprint: link.fingerprint,
                                                      code: link.code, name: phone)
                    self?.paired(link, at: address, claimed)
                    return
                } catch API.ClaimFailure.refused(let message) {
                    self?.failed(message)
                    return
                } catch API.ClaimFailure.unreachable(let message) {
                    lastProblem = message
                } catch {
                    lastProblem = API.describe(error)
                }
            }
            self?.failed(lastProblem)
        }
    }

    /// Pairing by typing: find the computer and show its fingerprint first.
    func pairByHand(address: String, code: String) {
        guard working == nil else { return }
        guard let normal = Address.normalise(address) else {
            problem = "That does not look like an address. It should be like 192.168.1.20:8443."
            return
        }
        let tidy = PairingCode.tidy(code)
        guard !tidy.isEmpty else {
            problem = "Type the code shown on your computer."
            return
        }
        working = "Looking for your computer…"
        problem = nil
        Task { [weak self] in
            let fingerprint = await API.certificateFingerprint(at: normal)
            guard let self = self else { return }
            self.working = nil
            if let fingerprint = fingerprint {
                self.check = FingerprintCheck(address: normal, code: tidy, fingerprint: fingerprint)
            } else {
                self.problem = "Nothing answered at that address. Check that the computer is on, Upgrade is open, "
                    + "and the phone is on the same Wi-Fi."
            }
        }
    }

    /// The user compared the fingerprint with the computer's and they match.
    func confirm(_ check: FingerprintCheck) {
        self.check = nil
        pair(PairingLink(addresses: [check.address], code: check.code, fingerprint: check.fingerprint))
    }

    private func paired(_ link: PairingLink, at address: String, _ claimed: API.Claimed) {
        working = nil
        // Pairing again with the same computer replaces the old pairing.
        for old in connections where old.kind == .paired && old.fingerprint == link.fingerprint {
            store.removeSecret(for: old.id)
        }
        connections.removeAll { $0.kind == .paired && $0.fingerprint == link.fingerprint }

        let connection = SavedConnection(
            id: UUID().uuidString, kind: .paired, name: Address.host(of: address),
            addresses: [address] + link.addresses.filter { $0 != address },
            fingerprint: link.fingerprint, deviceID: claimed.deviceID, lastGoodAddress: address)
        let kept = store.setSecret(claimed.deviceToken, for: connection.id)
        connections.append(connection)
        store.save(connections)
        Haptics.success()
        connect(to: connection)
        live.profile.merge(claimed.profile)
        if !kept {
            flash("This pairing could not be saved on the phone. It works until you close the app.")
        }
    }

    // MARK: Signing in to a hosted Upgrade

    func signIn(address: String, email: String, password: String) {
        guard working == nil else { return }
        guard let normal = Address.normalise(address) else {
            problem = "That does not look like an address. It should be like upgrade.example.com."
            return
        }
        let who = email.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !who.isEmpty, !password.isEmpty else {
            problem = "Type your email and password."
            return
        }
        working = "Signing in…"
        problem = nil
        Task { [weak self] in
            do {
                let token = try await API.signIn(address: normal, email: who, password: password)
                self?.signedIn(at: normal, email: who, token: token)
            } catch let failure as Problem {
                self?.failed(failure.message)
            } catch {
                self?.failed(API.describe(error))
            }
        }
    }

    private func signedIn(at address: String, email: String, token: String) {
        working = nil
        for old in connections where old.kind == .hosted && old.addresses.first == address {
            store.removeSecret(for: old.id)
        }
        connections.removeAll { $0.kind == .hosted && $0.addresses.first == address }

        let connection = SavedConnection(id: UUID().uuidString, kind: .hosted, name: Address.host(of: address),
                                         addresses: [address], email: email, lastGoodAddress: address)
        let kept = store.setSecret(token, for: connection.id)
        connections.append(connection)
        store.save(connections)
        Haptics.success()
        connect(to: connection)
        if !kept {
            flash("This sign-in could not be saved on the phone. It works until you close the app.")
        }
    }

    private func failed(_ message: String) {
        working = nil
        problem = message
        Haptics.failure()
    }

    // MARK: The connection

    private func openLink() {
        guard wantsLink, inForeground, socket == nil, let connection = active else { return }
        retryTask?.cancel()
        guard let secret = store.secret(for: connection.id) else {
            wantsLink = false
            link = .stopped(connection.kind == .paired
                ? "This phone's pairing is no longer saved. Pair it again."
                : "Your sign-in is no longer saved. Sign in again.")
            return
        }
        // A login token lasts half an hour: get a fresh one first.
        if connection.kind == .hosted, !renewedLogin, LoginToken.isExpired(secret) {
            renewLogin(connection)
            return
        }
        if addressQueue.isEmpty { addressQueue = connection.addressesToTry }
        guard !addressQueue.isEmpty else {
            wantsLink = false
            link = .stopped("This connection has no address. Remove it and connect again.")
            return
        }
        let address = addressQueue.removeFirst()
        guard let url = Address.sessionURL(address) else {
            socketEnded(LiveSocket.Ending(closeCode: nil, wrongCertificate: false, reason: nil))
            return
        }
        currentAddress = address
        if case .retrying = link {} else { link = .connecting }

        let policy: TrustPolicy
        let credential: Credential
        switch connection.kind {
        case .paired:
            policy = .pinned(connection.fingerprint ?? "")
            credential = .device(secret)
        case .hosted:
            policy = .system
            credential = .token(secret)
        }
        let socket = LiveSocket(url: url, policy: policy)
        socket.onEvent = { [weak self] event in self?.handle(event) }
        socket.onAudio = { [weak self] audio in self?.speech(audio) }
        socket.onEnd = { [weak self] ending in self?.socketEnded(ending) }
        self.socket = socket
        socket.open(hello: .hello(credential: credential, name: UIDevice.current.name))

        // No "ready" in ten seconds: this address is not answering.
        readyTask?.cancel()
        readyTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 10_000_000_000)
            guard !Task.isCancelled else { return }
            self?.readyTimedOut()
        }
    }

    private func readyTimedOut() {
        guard let socket = socket, !live.isReady else { return }
        socket.close()
        socketEnded(LiveSocket.Ending(closeCode: nil, wrongCertificate: false, reason: nil))
    }

    private func renewLogin(_ connection: SavedConnection) {
        guard let address = connection.addresses.first else { return }
        renewedLogin = true
        link = .connecting
        Task { [weak self] in
            let token = await API.renew(address: address)
            guard let self = self, self.active?.id == connection.id, self.wantsLink else { return }
            if let token = token {
                self.store.setSecret(token, for: connection.id)
                self.openLink()
            } else {
                self.wantsLink = false
                self.link = .stopped("Your sign-in has run out. Sign in again.")
            }
        }
    }

    private func socketEnded(_ ending: LiveSocket.Ending) {
        socket = nil
        readyTask?.cancel()
        let wasOnline = live.isReady
        dropSession()
        guard wantsLink, let connection = active else { return }

        if ending.closeCode == LiveProtocol.closeUnauthenticated || ending.closeCode == LiveProtocol.closeForbidden {
            addressQueue = []
            if connection.kind == .hosted, !renewedLogin {
                renewLogin(connection)
                return
            }
            wantsLink = false
            link = .stopped(connection.kind == .paired
                ? "Your computer no longer knows this phone. Pair it again."
                : "Your sign-in has run out. Sign in again.")
            return
        }
        if wasOnline {
            // It worked a moment ago: start over from the address that worked.
            addressQueue = []
            backoff.reset()
        }
        guard inForeground else { return }
        if !addressQueue.isEmpty {
            openLink()
            return
        }
        let why: String
        if ending.wrongCertificate {
            why = "Something else answered at your computer's address. If Upgrade was reinstalled there, pair again."
        } else if connection.kind == .paired {
            why = "Can't reach your computer. Is it on, with Upgrade open, on this Wi-Fi?"
        } else {
            why = "Can't reach \(connection.name). Trying again…"
        }
        let delay = backoff.next()
        link = .retrying(why)
        retryTask?.cancel()
        retryTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
            guard !Task.isCancelled else { return }
            self?.openLink()
        }
    }

    private func closeLink() {
        retryTask?.cancel()
        readyTask?.cancel()
        socket?.close()
        socket = nil
        addressQueue = []
        dropSession()
    }

    /// Whatever was going on over the connection is over.
    private func dropSession() {
        wakeTask?.cancel()
        confirmTask?.cancel()
        run(voice.disconnected())
        microphone.stop()
        speaker.stop()
        speechOpen = false
        speechMuted = false
        holding = false
        touchDown = false
        touchTask?.cancel()
        pressStarted = nil
        live.connectionLost()
        meter.mic = 0
        meter.playback = 0
    }

    private func update(_ connection: SavedConnection) {
        if active?.id == connection.id { active = connection }
        if let index = connections.firstIndex(where: { $0.id == connection.id }) {
            connections[index] = connection
            store.save(connections)
        }
    }

    // MARK: What the brain says

    private func handle(_ event: ServerEvent) {
        live.apply(event)
        switch event {
        case .ready(let ready):
            readyTask?.cancel()
            link = .online
            backoff.reset()
            renewedLogin = false
            addressQueue = []
            if var connection = active {
                connection.lastGoodAddress = currentAddress
                if connection.kind == .paired, !ready.computer.name.isEmpty { connection.name = ready.computer.name }
                update(connection)
            }
            run(voice.ready(speech: ready.speech, listening: ready.listening, version: ready.version,
                            micAllowed: AudioSession.permission == .granted))
        case .computer(let info):
            if var connection = active, connection.kind == .paired, !info.name.isEmpty, connection.name != info.name {
                connection.name = info.name
                update(connection)
            }
        case .listening(let value):
            run(voice.heard(value))
        case .say(let say):
            speechMuted = false
            speechOpen = say.audio
            if say.audio { speaker.begin(rate: say.rate) }
        case .sayEnd:
            speechOpen = false
            speaker.end()
        case .confirm(let question):
            Haptics.question()
            startConfirmTimer(for: question.id)
        case .done(let ok, _):
            if ok { Haptics.success() } else { Haptics.failure() }
        case .status, .transcript, .step, .navigate, .profile, .settings, .error, .unknown:
            break
        }
    }

    /// A frame of the assistant's speech.
    private func speech(_ audio: Data) {
        guard speechOpen, !speechMuted else { return }
        speaker.add(audio)
    }

    // MARK: Talking

    /// A finger came down on the orb. A short touch is a tap (hands-free); a
    /// touch that lasts is a hold (speak while it is down).
    func orbTouchDown() {
        guard !touchDown else { return }
        touchDown = true
        touchTask?.cancel()
        touchTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(AppModel.holdAfter * 1_000_000_000))
            guard !Task.isCancelled, let self = self, self.touchDown else { return }
            self.orbPressBegan()
        }
    }

    /// The finger left the orb, or the touch was taken away by the system.
    func orbTouchUp() {
        guard touchDown else { return }
        touchDown = false
        touchTask?.cancel()
        if holding {
            orbPressEnded()
        } else {
            orbTapped()
        }
    }

    private func orbTapped() {
        guard isOnline else { return }
        Haptics.touch()
        guard live.speech.stt else {
            run(voice.tap(speaking: playing))
            return
        }
        withMicrophone { [weak self] in
            guard let self = self else { return }
            self.run(self.voice.tap(speaking: self.playing))
        }
    }

    private func orbPressBegan() {
        guard isOnline, !holding else { return }
        holding = true
        withMicrophone { [weak self] in
            // Still held? Asking for the microphone the first time takes a while.
            guard let self = self, self.holding else { return }
            Haptics.touch()
            self.pressStarted = Date()
            self.run(self.voice.pressBegan())
        }
    }

    private func orbPressEnded() {
        holding = false
        guard voice.mode == .pushToTalk else { return }
        let held = pressStarted.map { Date().timeIntervalSince($0) } ?? 0
        pressStarted = nil
        run(voice.pressEnded(heldFor: held))
    }

    /// Carries out what the voice session decided, in order.
    private func run(_ effects: [VoiceSession.Effect]) {
        for effect in effects {
            switch effect {
            case .startMic:
                do {
                    try microphone.start()
                } catch {
                    micFailedInRun = true
                }
            case .stopMic:
                microphone.stop()
                meter.mic = 0
            case .drainMic:
                microphone.drain()
            case .send(let message):
                socket?.send(message)
            case .stopPlayback:
                if playing || speechOpen { speechMuted = true }
                speaker.stop()
            case .startWakeTimer:
                startWakeTimer()
            case .cue:
                Haptics.listening()
                speaker.cue()
            case .notice(let notice):
                show(notice)
            }
        }
        if micFailedInRun {
            micFailedInRun = false
            run(voice.micFailed())
            flash("The microphone could not be opened.")
        }
    }

    private func micFrames(_ frames: [Data]) {
        guard let socket = socket else { return }
        // While the assistant talks through this phone, do not send it its own voice.
        if voice.mode == .handsFree, playing || (speechOpen && !speechMuted) { return }
        for frame in frames { socket.send(audio: frame) }
    }

    /// The microphone stopped by itself (a phone call, for one).
    private func micStopped() {
        meter.mic = 0
        run(voice.micFailed())
    }

    private func withMicrophone(_ action: @escaping () -> Void) {
        switch AudioSession.permission {
        case .granted:
            action()
        case .denied:
            flash("Upgrade is not allowed to use the microphone. Turn it on in Settings > Upgrade.")
        case .undetermined:
            AudioSession.requestPermission { [weak self] granted in
                if granted {
                    action()
                } else {
                    self?.flash("Without the microphone you can still type your requests.")
                }
            }
        }
    }

    private func startWakeTimer() {
        wakeTask?.cancel()
        wakeTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(VoiceSession.wakeTimeout * 1_000_000_000))
            guard !Task.isCancelled, let self = self else { return }
            self.run(self.voice.wakeTimedOut())
        }
    }

    private func show(_ notice: VoiceSession.Notice) {
        switch notice {
        case .speechUnavailable:
            flash("Speech is not set up on the other side. Type your request instead.")
        case .noAnswer:
            flash("\(live.profile.assistant) did not start listening. Try again.")
        case .holdToTalk:
            flash("Press and hold the orb while you speak.")
        }
    }

    private func flash(_ text: String) {
        notice = text
        noticeTask?.cancel()
        noticeTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 4_500_000_000)
            guard !Task.isCancelled else { return }
            self?.notice = nil
        }
    }

    // MARK: Typing, stopping, answering

    /// Sends a typed request. False when there is nothing to send it to.
    func send(text: String) -> Bool {
        let request = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !request.isEmpty, isOnline, let socket = socket else { return false }
        socket.send(.text(request))
        return true
    }

    /// Stops the running request and the speech.
    func stopRequest() {
        if playing || speechOpen { speechMuted = true }
        speaker.stop()
        socket?.send(.stop)
    }

    func answer(_ question: Confirmation, allow: Bool) {
        socket?.send(.confirmReply(id: question.id, ok: allow))
        confirmTask?.cancel()
        live.closeConfirmation()
    }

    /// A question nobody answers counts as "no" after a minute: stop showing it.
    private func startConfirmTimer(for id: String) {
        confirmTask?.cancel()
        confirmTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(LiveProtocol.confirmTimeout * 1_000_000_000))
            guard !Task.isCancelled, let self = self, self.live.confirmation?.id == id else { return }
            self.live.closeConfirmation()
        }
    }

    // MARK: Settings

    func setSpeak(_ on: Bool) {
        guard isOnline else { return }
        let patch = SettingsPatch(speak: on)
        socket?.send(.settings(patch))
        live.apply(.settings(patch))
        if !on { speaker.stop() }
    }

    func setConfirmations(_ on: Bool) {
        guard isOnline else { return }
        let patch = SettingsPatch(confirmations: on)
        socket?.send(.settings(patch))
        live.apply(.settings(patch))
    }

    /// Keep the microphone open for the wake word while the app is in front.
    func setWakeWord(_ on: Bool) {
        guard var connection = active else { return }
        connection.listensForWakeWord = on
        update(connection)
        if on {
            // The choice is kept even if the microphone is refused for now.
            run(voice.setWakeWord(true, micAllowed: false))
            withMicrophone { [weak self] in
                guard let self = self else { return }
                self.run(self.voice.setWakeWord(true, micAllowed: true))
            }
        } else {
            run(voice.setWakeWord(false, micAllowed: AudioSession.permission == .granted))
        }
    }

    /// Changes the assistant's name and what it calls the user.
    func saveProfile(assistant: String, user: String) {
        guard isOnline else { return }
        var patch = ProfilePatch()
        let name = assistant.trimmingCharacters(in: .whitespacesAndNewlines)
        if !name.isEmpty, name != live.profile.assistant { patch.assistant = name }
        let who = user.trimmingCharacters(in: .whitespacesAndNewlines)
        if who != live.profile.user { patch.user = who }
        guard !patch.isEmpty else { return }
        socket?.send(.profile(patch))
        live.apply(.profile(patch))
    }
}
#endif
