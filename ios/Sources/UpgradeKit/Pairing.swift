import Foundation

/// An Upgrade address in the one form the app keeps: "https://host" or
/// "https://host:port", nothing after it.
public enum Address {
    /// Tidies what a person typed or a QR code held. Nil when it cannot be an
    /// https address. A missing scheme means https; plain http is refused,
    /// because the app sends a pairing code or a password to this address.
    public static func normalise(_ input: String) -> String? {
        var text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !text.contains(" ") else { return nil }
        if !text.contains("://") { text = "https://" + text }
        guard var parts = URLComponents(string: text),
              let scheme = parts.scheme?.lowercased(), scheme == "https",
              let host = parts.host, !host.isEmpty else { return nil }
        parts.scheme = "https"
        parts.user = nil
        parts.password = nil
        parts.path = ""
        parts.query = nil
        parts.fragment = nil
        if parts.port == 443 { parts.port = nil }
        return parts.string
    }

    /// The host of a normalised address, for showing.
    public static func host(of address: String) -> String {
        URLComponents(string: address)?.host ?? address
    }

    /// `path` on `address`, e.g. "/api/v1/live/pair/claim".
    public static func url(_ address: String, path: String) -> URL? {
        guard var parts = URLComponents(string: address) else { return nil }
        parts.path = path
        return parts.url
    }

    public static func claimURL(_ address: String) -> URL? {
        url(address, path: "/api/v1/live/pair/claim")
    }

    public static func loginURL(_ address: String) -> URL? {
        url(address, path: "/api/v1/auth/login")
    }

    public static func refreshURL(_ address: String) -> URL? {
        url(address, path: "/api/v1/auth/refresh-token")
    }

    /// The Live WebSocket: the same host over wss.
    public static func sessionURL(_ address: String) -> URL? {
        guard var parts = URLComponents(string: address) else { return nil }
        parts.scheme = "wss"
        parts.path = "/api/v1/live/session"
        return parts.url
    }
}

/// What the pairing QR code on the computer holds:
/// `upgrade://pair?a=<address>&a=<address>&c=<code>&f=<fingerprint>`.
public struct PairingLink: Equatable {
    public enum Problem: Error, Equatable {
        /// Not an Upgrade pairing link at all.
        case notAPairingLink
        case noAddress
        case noCode
        /// The certificate fingerprint is missing or is not a SHA-256 in hex.
        case badFingerprint
    }

    /// Where the computer can be reached, best first, normalised.
    public var addresses: [String]
    public var code: String
    /// SHA-256 of the computer's certificate: 64 lowercase hex digits.
    public var fingerprint: String

    public init(addresses: [String], code: String, fingerprint: String) {
        self.addresses = addresses
        self.code = code
        self.fingerprint = fingerprint
    }

    public static func parse(_ text: String) -> Result<PairingLink, Problem> {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parts = URLComponents(string: trimmed),
              parts.scheme?.lowercased() == "upgrade",
              (parts.host ?? "").lowercased() == "pair" else {
            return .failure(.notAPairingLink)
        }
        let items = parts.queryItems ?? []
        var addresses: [String] = []
        for item in items where item.name == "a" {
            if let address = Address.normalise(item.value ?? ""), !addresses.contains(address) {
                addresses.append(address)
            }
        }
        guard !addresses.isEmpty else { return .failure(.noAddress) }
        let code = PairingCode.tidy(items.first(where: { $0.name == "c" })?.value ?? "")
        guard !code.isEmpty else { return .failure(.noCode) }
        guard let fingerprint = Fingerprint.normalise(items.first(where: { $0.name == "f" })?.value ?? "") else {
            return .failure(.badFingerprint)
        }
        return .success(PairingLink(addresses: addresses, code: code, fingerprint: fingerprint))
    }
}

public enum PairingCode {
    /// A typed code without the spaces and dashes people add.
    public static func tidy(_ input: String) -> String {
        String(input.filter { !$0.isWhitespace && $0 != "-" })
    }
}

/// SHA-256 certificate fingerprints, as hex text.
public enum Fingerprint {
    /// 64 lowercase hex digits, or nil. Colons, spaces and dashes are dropped.
    public static func normalise(_ input: String) -> String? {
        let hex = input.lowercased().filter { $0 != ":" && $0 != "-" && !$0.isWhitespace }
        guard hex.count == 64, hex.allSatisfy({ $0.isASCII && $0.isHexDigit }) else { return nil }
        return String(hex)
    }

    /// Whether two fingerprints are the same certificate, however each is written.
    public static func matches(_ one: String, _ other: String) -> Bool {
        guard let a = normalise(one), let b = normalise(other) else { return false }
        var difference: UInt8 = 0
        for (x, y) in zip(a.utf8, b.utf8) { difference |= x ^ y }
        return difference == 0
    }

    public static func hex<Bytes: Sequence>(_ bytes: Bytes) -> String where Bytes.Element == UInt8 {
        let digits = Array("0123456789abcdef".utf8)
        var text = [UInt8]()
        for byte in bytes {
            text.append(digits[Int(byte >> 4)])
            text.append(digits[Int(byte & 0x0f)])
        }
        return String(decoding: text, as: UTF8.self)
    }

    /// The fingerprint in groups, for a person to compare: "3fa9 0c1e ...".
    public static func grouped(_ fingerprint: String, size: Int = 4) -> [String] {
        let hex = Array(normalise(fingerprint) ?? fingerprint)
        guard size > 0 else { return [String(hex)] }
        return stride(from: 0, to: hex.count, by: size).map { start in
            String(hex[start..<min(start + size, hex.count)])
        }
    }
}

/// A connection the phone remembers. The secret that goes with it (the device
/// token or the login token) is kept apart, in the Keychain, under `id`.
public struct SavedConnection: Codable, Equatable, Identifiable {
    public enum Kind: String, Codable {
        /// A computer on the same network, joined with a pairing code.
        case paired
        /// An Upgrade server, signed in to with email and password.
        case hosted
    }

    public var id: String
    public var kind: Kind
    /// What to call it: the computer's name once known, else its host.
    public var name: String
    /// Where it can be reached, normalised. A hosted server has one.
    public var addresses: [String]
    /// Paired only: the certificate the phone trusts, and nothing else.
    public var fingerprint: String?
    /// Paired only: the id the computer knows this phone by.
    public var deviceID: String?
    /// Hosted only: who is signed in.
    public var email: String?
    /// The address that worked last time: tried first.
    public var lastGoodAddress: String?
    /// Keep the microphone open for the wake word while the app is in front.
    public var listensForWakeWord: Bool

    public init(id: String, kind: Kind, name: String, addresses: [String], fingerprint: String? = nil,
                deviceID: String? = nil, email: String? = nil, lastGoodAddress: String? = nil,
                listensForWakeWord: Bool = false) {
        self.id = id
        self.kind = kind
        self.name = name
        self.addresses = addresses
        self.fingerprint = fingerprint
        self.deviceID = deviceID
        self.email = email
        self.lastGoodAddress = lastGoodAddress
        self.listensForWakeWord = listensForWakeWord
    }

    /// The addresses in the order to try them.
    public var addressesToTry: [String] {
        guard let good = lastGoodAddress, addresses.contains(good) else { return addresses }
        return [good] + addresses.filter { $0 != good }
    }

    public static func encode(_ connections: [SavedConnection]) -> Data? {
        try? JSONEncoder().encode(connections)
    }

    public static func decode(_ data: Data) -> [SavedConnection] {
        (try? JSONDecoder().decode([SavedConnection].self, from: data)) ?? []
    }
}

/// How long to wait before the next try at connecting: 1, 2, 4, 8, then 15
/// seconds at most.
public struct Backoff: Equatable {
    public let base: Double
    public let cap: Double
    public private(set) var attempts = 0

    public init(base: Double = 1, cap: Double = 15) {
        self.base = base
        self.cap = cap
    }

    public mutating func next() -> Double {
        let delay = min(cap, base * pow(2, Double(min(attempts, 16))))
        attempts += 1
        return delay
    }

    public mutating func reset() {
        attempts = 0
    }
}

/// A login token is a JWT; the phone only needs to know when it runs out.
public enum LoginToken {
    /// When the token expires, read from its payload. Nil when it has no
    /// readable expiry.
    public static func expiry(of token: String) -> Date? {
        let parts = token.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 3 else { return nil }
        var payload = String(parts[1]).replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        while payload.count % 4 != 0 { payload.append("=") }
        guard let data = Data(base64Encoded: payload),
              let text = String(data: data, encoding: .utf8),
              let seconds = JSONValue.parse(text)?["exp"]?.doubleValue else { return nil }
        return Date(timeIntervalSince1970: seconds)
    }

    /// True when the token is past its expiry, or will be within `leeway`
    /// seconds. A token with no readable expiry counts as still good: the
    /// server has the last word.
    public static func isExpired(_ token: String, now: Date = Date(), leeway: Double = 60) -> Bool {
        guard let expiry = expiry(of: token) else { return false }
        return expiry.timeIntervalSince(now) <= leeway
    }
}
