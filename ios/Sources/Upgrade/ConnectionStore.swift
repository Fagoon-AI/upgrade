#if canImport(UIKit)
import Foundation
import UpgradeKit

/// What the phone remembers between launches: the connections (in the app's
/// preferences) and their secrets (in the Keychain).
final class ConnectionStore {
    private let defaults = UserDefaults.standard
    private let listKey = "upgrade.connections.v1"
    private let activeKey = "upgrade.connections.active"
    /// Secrets the Keychain refused to keep: good until the app closes.
    private var unsaved: [String: String] = [:]

    func load() -> [SavedConnection] {
        guard let data = defaults.data(forKey: listKey) else { return [] }
        return SavedConnection.decode(data)
    }

    func save(_ connections: [SavedConnection]) {
        defaults.set(SavedConnection.encode(connections), forKey: listKey)
    }

    /// The connection to open at launch.
    var activeID: String? {
        get { defaults.string(forKey: activeKey) }
        set { defaults.set(newValue, forKey: activeKey) }
    }

    func secret(for id: String) -> String? {
        unsaved[id] ?? Keychain.load(for: id)
    }

    /// Keeps the secret. False when it could only be kept until the app
    /// closes, because the Keychain refused it.
    @discardableResult
    func setSecret(_ secret: String, for id: String) -> Bool {
        if Keychain.save(secret, for: id) {
            unsaved[id] = nil
            return true
        }
        unsaved[id] = secret
        return false
    }

    func removeSecret(for id: String) {
        unsaved[id] = nil
        Keychain.delete(for: id)
    }
}
#endif
