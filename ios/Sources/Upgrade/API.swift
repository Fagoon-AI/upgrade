#if canImport(UIKit)
import Foundation
import UpgradeKit

/// Something went wrong that the user can be told in a sentence.
struct Problem: Error, Equatable {
    let message: String

    init(_ message: String) {
        self.message = message
    }
}

/// The few plain HTTPS requests the app makes: claiming a pairing code,
/// signing in, renewing a login. Everything else goes over the Live socket.
enum API {
    struct Claimed {
        let deviceToken: String
        let deviceID: String
        let profile: ProfilePatch
    }

    /// Why a request to a computer failed.
    enum ClaimFailure: Error {
        /// This address did not answer: another address may.
        case unreachable(String)
        /// The computer answered and said no, or is not who it should be:
        /// trying another address will not help.
        case refused(String)
    }

    // MARK: Pairing

    /// Reads the fingerprint of the certificate at `address` without sending
    /// anything: the connection is dropped as soon as the certificate is seen.
    static func certificateFingerprint(at address: String) async -> String? {
        guard let url = Address.claimURL(address) else { return nil }
        let delegate = TrustDelegate(policy: .inspect)
        let session = URLSession(configuration: configuration(), delegate: delegate, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: url)
        request.httpMethod = "HEAD"
        _ = try? await session.data(for: request)
        return delegate.check.seenFingerprint
    }

    /// Trades the pairing code for a device token, talking only to the
    /// computer whose certificate has `fingerprint`.
    static func claim(address: String, fingerprint: String, code: String, name: String) async throws -> Claimed {
        guard let url = Address.claimURL(address) else { throw ClaimFailure.unreachable("That address is not valid.") }
        let delegate = TrustDelegate(policy: .pinned(fingerprint))
        let session = URLSession(configuration: configuration(), delegate: delegate, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data(JSONValue.object(["code": .string(code), "name": .string(name)]).text.utf8)

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            if delegate.check.refusedCertificate {
                throw ClaimFailure.refused("The computer at this address is not the one that showed the code. "
                    + "Open pairing on your computer again and scan the new code.")
            }
            throw ClaimFailure.unreachable(describe(error))
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        let json = JSONValue.parse(String(decoding: data, as: UTF8.self))
        guard (200..<300).contains(status) else {
            let detail = json?["detail"]?.stringValue ?? json?["message"]?.stringValue
            throw ClaimFailure.refused(detail ?? "The code was not accepted. It may have run out: "
                + "open pairing on your computer again for a new one.")
        }
        guard let token = json?["device"]?.stringValue, !token.isEmpty else {
            throw ClaimFailure.refused("The computer answered, but not with a pairing. Update Upgrade on it.")
        }
        return Claimed(deviceToken: token, deviceID: json?["id"]?.looseString ?? "",
                       profile: profilePatch(json?["profile"]))
    }

    // MARK: A hosted Upgrade

    /// Signs in with email and password. The answer is a login token; the
    /// server also sets a refresh cookie, which the system keeps for `renew`.
    static func signIn(address: String, email: String, password: String) async throws -> String {
        guard let url = Address.loginURL(address) else { throw Problem("That address is not valid.") }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 20
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data(JSONValue.object(["email": .string(email), "password": .string(password)]).text.utf8)

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await URLSession.shared.data(for: request)
        } catch {
            throw Problem(describe(error))
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        let json = JSONValue.parse(String(decoding: data, as: UTF8.self))
        if (200..<300).contains(status), let token = json?["token"]?.stringValue, !token.isEmpty {
            return token
        }
        if status == 404 || json == nil {
            throw Problem("No Upgrade server answered at that address.")
        }
        throw Problem("The email or password is not right.")
    }

    /// Gets a fresh login token with the refresh cookie from the last sign-in.
    /// Nil when the server no longer accepts it: the user has to sign in again.
    static func renew(address: String) async -> String? {
        guard let url = Address.refreshURL(address) else { return nil }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = 20
        guard let (_, response) = try? await URLSession.shared.data(for: request),
              let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else { return nil }
        // The new token comes back as the "jwt" cookie.
        let cookies = HTTPCookieStorage.shared.cookies(for: url) ?? []
        return cookies.first(where: { $0.name == "jwt" && !$0.value.isEmpty })?.value
    }

    /// Forgets the cookies of a hosted server: signing out on this phone.
    static func forgetCookies(address: String) {
        guard let url = URL(string: address) else { return }
        for cookie in HTTPCookieStorage.shared.cookies(for: url) ?? [] {
            HTTPCookieStorage.shared.deleteCookie(cookie)
        }
    }

    // MARK: Helpers

    /// For requests to a paired computer: nothing kept on disk, short waits.
    private static func configuration() -> URLSessionConfiguration {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 8
        configuration.timeoutIntervalForResource = 15
        configuration.waitsForConnectivity = false
        return configuration
    }

    private static func profilePatch(_ json: JSONValue?) -> ProfilePatch {
        ProfilePatch(assistant: json?["assistant"]?.stringValue, user: json?["user"]?.stringValue,
                     persona: json?["persona"]?.stringValue, voice: json?["voice"]?.stringValue,
                     wake: json?["wake"]?.boolValue, greeting: json?["greeting"]?.boolValue,
                     onboarded: json?["onboarded"]?.boolValue)
    }

    /// A network error in words a person can act on.
    static func describe(_ error: Error) -> String {
        guard let failure = error as? URLError else { return "The connection failed." }
        switch failure.code {
        case .notConnectedToInternet, .dataNotAllowed:
            return "This phone is not connected to a network."
        case .timedOut, .cannotConnectToHost, .cannotFindHost, .networkConnectionLost, .dnsLookupFailed:
            return "Nothing answered at that address. Check that the computer is on, Upgrade is open, "
                + "and the phone is on the same Wi-Fi."
        case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
             .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid, .clientCertificateRejected:
            return "A secure connection could not be made to that address."
        case .appTransportSecurityRequiresSecureConnection:
            return "iOS blocked the connection because it is not secure."
        case .cancelled:
            return "The connection was refused."
        default:
            return "The connection failed (\(failure.code.rawValue))."
        }
    }
}
#endif
