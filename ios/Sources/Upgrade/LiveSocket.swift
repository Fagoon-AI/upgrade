#if canImport(UIKit)
import Foundation
import UpgradeKit

/// One WebSocket to the Live brain, at one address.
///
/// Everything here happens on the main thread: the session's delegate queue
/// is the main queue, and each callback from the system is passed on from
/// there. The owner is told what arrives through the three closures; a
/// socket that has closed is finished and is not reused.
final class LiveSocket: NSObject, URLSessionWebSocketDelegate, @unchecked Sendable {
    /// How a socket ended.
    struct Ending {
        /// The WebSocket close code, if the brain closed it (4401: it does
        /// not know this phone or login).
        var closeCode: Int?
        /// The server showed a certificate other than the pinned one.
        var wrongCertificate = false
        /// What went wrong, in words, when the connection failed.
        var reason: String?
    }

    var onEvent: ((ServerEvent) -> Void)?
    var onAudio: ((Data) -> Void)?
    var onEnd: ((Ending) -> Void)?

    private let url: URL
    private let check: TrustCheck
    private var session: URLSession?
    private var task: URLSessionWebSocketTask?
    private var finished = false
    private var awaitingPong = false
    private var generation = 0

    /// Seconds between pings. A ping that is still unanswered when the next
    /// one is due means the connection is dead.
    private let pingEvery: Double = 15

    init(url: URL, policy: TrustPolicy) {
        self.url = url
        self.check = TrustCheck(policy: policy)
        super.init()
    }

    /// Connects and says hello.
    func open(hello: ClientMessage) {
        guard session == nil, !finished else { return }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.waitsForConnectivity = false
        configuration.timeoutIntervalForRequest = 15
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: OperationQueue.main)
        let task = session.webSocketTask(with: url)
        self.session = session
        self.task = task
        task.resume()
        send(hello)
        receive()
        schedulePing()
    }

    func send(_ message: ClientMessage) {
        guard !finished, let task = task else { return }
        task.send(.string(message.text)) { [weak self] error in
            guard let self = self, let error = error else { return }
            DispatchQueue.main.async { self.failed(error) }
        }
    }

    func send(audio: Data) {
        guard !finished, let task = task else { return }
        task.send(.data(audio)) { [weak self] error in
            guard let self = self, let error = error else { return }
            DispatchQueue.main.async { self.failed(error) }
        }
    }

    /// Closes the socket. No `onEnd` follows: the owner asked for it.
    func close() {
        guard !finished else { return }
        finished = true
        onEvent = nil
        onAudio = nil
        onEnd = nil
        task?.cancel(with: .goingAway, reason: nil)
        tearDown()
    }

    // MARK: Receiving

    private func receive() {
        guard !finished, let task = task else { return }
        task.receive { [weak self] result in
            guard let self = self else { return }
            DispatchQueue.main.async { self.received(result) }
        }
    }

    private func received(_ result: Result<URLSessionWebSocketTask.Message, Error>) {
        guard !finished else { return }
        switch result {
        case .success(let message):
            switch message {
            case .string(let text):
                if let event = ServerEvent.decode(text) { onEvent?(event) }
            case .data(let data):
                onAudio?(data)
            @unknown default:
                break
            }
            receive()
        case .failure(let error):
            failed(error)
        }
    }

    // MARK: Keeping it alive

    private func schedulePing() {
        generation += 1
        let mine = generation
        DispatchQueue.main.asyncAfter(deadline: .now() + pingEvery) { [weak self] in
            self?.ping(mine)
        }
    }

    private func ping(_ expected: Int) {
        guard !finished, expected == generation, let task = task else { return }
        if awaitingPong {
            finish(Ending(closeCode: nil, wrongCertificate: false, reason: "The connection went quiet."))
            return
        }
        awaitingPong = true
        task.sendPing { [weak self] error in
            guard let self = self, error == nil else { return }
            DispatchQueue.main.async { self.awaitingPong = false }
        }
        schedulePing()
    }

    // MARK: Ending

    /// A send or receive failed. The close frame, if there was one, may
    /// arrive a moment later through the delegate: give it that moment, so
    /// that the close code is not lost.
    private func failed(_ error: Error?) {
        guard !finished else { return }
        let reason = error.map { API.describe($0) }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in
            guard let self = self, !self.finished else { return }
            let code = self.task?.closeCode.rawValue ?? 0
            self.finish(Ending(closeCode: code > 0 ? code : nil,
                               wrongCertificate: self.check.refusedCertificate, reason: reason))
        }
    }

    private func finish(_ ending: Ending) {
        guard !finished else { return }
        finished = true
        let report = onEnd
        onEvent = nil
        onAudio = nil
        onEnd = nil
        task?.cancel(with: .goingAway, reason: nil)
        tearDown()
        report?(ending)
    }

    private func tearDown() {
        generation += 1
        session?.invalidateAndCancel()
        session = nil
        task = nil
    }

    // MARK: URLSession delegate (called on the main queue)

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let (disposition, credential) = check.answer(challenge)
        completionHandler(disposition, credential)
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        let code = closeCode.rawValue
        let text = reason.flatMap { String(data: $0, encoding: .utf8) }
        DispatchQueue.main.async { [weak self] in
            self?.finish(Ending(closeCode: code > 0 ? code : nil, wrongCertificate: false, reason: text))
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error = error else { return }
        DispatchQueue.main.async { [weak self] in
            self?.failed(error)
        }
    }
}
#endif
