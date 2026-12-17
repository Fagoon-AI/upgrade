// Part of the Linux check, not of the app: what Foundation on Linux keeps in
// a second module, and the few names it lacks.
@_exported import FoundationNetworking
import Foundation
import Security

extension URLProtectionSpace {
    var serverTrust: SecTrust? { nil }
}

extension URLCredential {
    convenience init(trust: SecTrust) {
        self.init(user: "", password: "", persistence: .none)
    }
}

/// Stands in for Keychain.swift, which is all Security calls.
enum Keychain {
    @discardableResult
    static func save(_ secret: String, for id: String) -> Bool { true }
    static func load(for id: String) -> String? { nil }
    static func delete(for id: String) {}
}

/// Linux marks the real one unavailable.
let NSURLAuthenticationMethodServerTrust = "NSURLAuthenticationMethodServerTrust"

/// On Apple platforms this delegate method is optional; on Linux it is not.
extension LiveSocket {
    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didOpenWithProtocol protocol: String?) {}
}
