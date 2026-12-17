#if canImport(UIKit)
import CryptoKit
import Foundation
import Security
import UpgradeKit

/// How a connection decides that the server is the one it should be.
enum TrustPolicy {
    /// The system's normal certificate check: a hosted Upgrade.
    case system
    /// Exactly this certificate (its SHA-256, in hex) and no other: a paired
    /// computer, whose certificate is its own and signed by nobody.
    case pinned(String)
    /// Read the certificate's fingerprint and go no further: pairing by
    /// hand, before the user has confirmed the fingerprint. Nothing is sent.
    case inspect
}

/// Answers the TLS challenge for one connection, as its policy says, and
/// remembers what it saw.
final class TrustCheck: @unchecked Sendable {
    let policy: TrustPolicy
    private let lock = NSLock()
    private var seen: String?
    private var refused = false

    init(policy: TrustPolicy) {
        self.policy = policy
    }

    /// The fingerprint of the certificate the server showed, if it showed one.
    var seenFingerprint: String? {
        lock.lock()
        defer { lock.unlock() }
        return seen
    }

    /// The server showed a certificate other than the pinned one.
    var refusedCertificate: Bool {
        lock.lock()
        defer { lock.unlock() }
        return refused
    }

    func answer(_ challenge: URLAuthenticationChallenge) -> (URLSession.AuthChallengeDisposition, URLCredential?) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              let trust = challenge.protectionSpace.serverTrust else {
            return (.performDefaultHandling, nil)
        }
        let fingerprint = TrustCheck.fingerprint(of: trust)
        lock.lock()
        seen = fingerprint
        lock.unlock()

        switch policy {
        case .system:
            return (.performDefaultHandling, nil)
        case .inspect:
            return (.cancelAuthenticationChallenge, nil)
        case .pinned(let expected):
            if let fingerprint = fingerprint, Fingerprint.matches(fingerprint, expected) {
                return (.useCredential, URLCredential(trust: trust))
            }
            lock.lock()
            refused = true
            lock.unlock()
            return (.cancelAuthenticationChallenge, nil)
        }
    }

    /// SHA-256 of the server's own certificate (the first in the chain), in
    /// its DER form, as hex.
    static func fingerprint(of trust: SecTrust) -> String? {
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let leaf = chain.first else { return nil }
        let der = SecCertificateCopyData(leaf) as Data
        return Fingerprint.hex(SHA256.hash(data: der))
    }
}

/// A URLSession delegate that does nothing but the trust check. Used for the
/// few plain requests (pairing, sign-in); the Live socket has its own.
final class TrustDelegate: NSObject, URLSessionDelegate {
    let check: TrustCheck

    init(policy: TrustPolicy) {
        check = TrustCheck(policy: policy)
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let (disposition, credential) = check.answer(challenge)
        completionHandler(disposition, credential)
    }
}
#endif
