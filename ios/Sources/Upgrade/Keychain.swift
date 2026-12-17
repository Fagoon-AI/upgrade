#if canImport(UIKit)
import Foundation
import Security

/// The phone's secrets: one device token or login token per saved connection.
/// They stay on this phone (no iCloud Keychain, no backup to another device).
enum Keychain {
    private static let service = "ai.fagoon.upgrade.connection"

    private static func query(for id: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: id,
        ]
    }

    /// Stores `secret` under `id`, replacing what was there. False when the
    /// Keychain refused.
    @discardableResult
    static func save(_ secret: String, for id: String) -> Bool {
        SecItemDelete(query(for: id) as CFDictionary)
        var item = query(for: id)
        item[kSecValueData as String] = Data(secret.utf8)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    static func load(for id: String) -> String? {
        var search = query(for: id)
        search[kSecReturnData as String] = true
        search[kSecMatchLimit as String] = kSecMatchLimitOne
        var found: CFTypeRef?
        guard SecItemCopyMatching(search as CFDictionary, &found) == errSecSuccess,
              let data = found as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func delete(for id: String) {
        SecItemDelete(query(for: id) as CFDictionary)
    }
}
#endif
