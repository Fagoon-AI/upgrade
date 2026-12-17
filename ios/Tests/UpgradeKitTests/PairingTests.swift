import XCTest
@testable import UpgradeKit

final class PairingTests: XCTestCase {
    private let print64 = "3fa90c1e5b7d2a4468f0c9e1b2d3a4f5061728394a5b6c7d8e9f0a1b2c3d4e5f"

    // MARK: Addresses

    func testAddressesAreTidied() {
        XCTAssertEqual(Address.normalise("https://192.168.1.20:8443"), "https://192.168.1.20:8443")
        XCTAssertEqual(Address.normalise("  192.168.1.20:8443 \n"), "https://192.168.1.20:8443")
        XCTAssertEqual(Address.normalise("HTTPS://Upgrade.Example.com/"), "https://Upgrade.Example.com")
        XCTAssertEqual(Address.normalise("upgrade.example.com/app/live?x=1#top"), "https://upgrade.example.com")
        XCTAssertEqual(Address.normalise("https://upgrade.example.com:443"), "https://upgrade.example.com")
        XCTAssertEqual(Address.normalise("https://user:secret@upgrade.example.com"), "https://upgrade.example.com")
    }

    func testWhatIsNotAnHTTPSAddressIsRefused() {
        XCTAssertNil(Address.normalise(""))
        XCTAssertNil(Address.normalise("   "))
        XCTAssertNil(Address.normalise("http://192.168.1.20:8000"))
        XCTAssertNil(Address.normalise("ftp://example.com"))
        XCTAssertNil(Address.normalise("two words"))
        XCTAssertNil(Address.normalise("https://"))
    }

    func testEndpoints() {
        let address = "https://192.168.1.20:8443"
        XCTAssertEqual(Address.claimURL(address)?.absoluteString, "https://192.168.1.20:8443/api/v1/live/pair/claim")
        XCTAssertEqual(Address.loginURL(address)?.absoluteString, "https://192.168.1.20:8443/api/v1/auth/login")
        XCTAssertEqual(Address.refreshURL(address)?.absoluteString,
                       "https://192.168.1.20:8443/api/v1/auth/refresh-token")
        XCTAssertEqual(Address.sessionURL(address)?.absoluteString, "wss://192.168.1.20:8443/api/v1/live/session")
        XCTAssertEqual(Address.sessionURL("https://upgrade.example.com")?.absoluteString,
                       "wss://upgrade.example.com/api/v1/live/session")
        XCTAssertEqual(Address.host(of: address), "192.168.1.20")
    }

    // MARK: The pairing link

    func testThePairingLinkIsRead() {
        let link = "upgrade://pair?a=https://192.168.1.20:8443&a=https://10.0.0.5:8443&c=481205&f=\(print64)"
        XCTAssertEqual(PairingLink.parse(link), .success(PairingLink(
            addresses: ["https://192.168.1.20:8443", "https://10.0.0.5:8443"], code: "481205", fingerprint: print64)))
    }

    func testThePairingLinkMayBePercentEncoded() {
        let link = "upgrade://pair?a=https%3A%2F%2F192.168.1.20%3A8443&c=481205&f=\(print64.uppercased())"
        XCTAssertEqual(PairingLink.parse(link), .success(PairingLink(
            addresses: ["https://192.168.1.20:8443"], code: "481205", fingerprint: print64)))
    }

    func testThePairingLinkToleratesNoiseAroundIt() {
        let colons = stride(from: 0, to: 64, by: 2).map { start -> String in
            let from = print64.index(print64.startIndex, offsetBy: start)
            return String(print64[from..<print64.index(from, offsetBy: 2)])
        }.joined(separator: ":")
        let link = "  UPGRADE://pair?a=192.168.1.20:8443&a=192.168.1.20:8443&c=481%20205&f=\(colons)\n"
        XCTAssertEqual(PairingLink.parse(link), .success(PairingLink(
            addresses: ["https://192.168.1.20:8443"], code: "481205", fingerprint: print64)))
    }

    func testABrokenPairingLinkSaysWhatIsWrong() {
        XCTAssertEqual(PairingLink.parse("https://example.com"), .failure(.notAPairingLink))
        XCTAssertEqual(PairingLink.parse("upgrade://open?a=https://1.2.3.4"), .failure(.notAPairingLink))
        XCTAssertEqual(PairingLink.parse("hello"), .failure(.notAPairingLink))
        XCTAssertEqual(PairingLink.parse("upgrade://pair?c=481205&f=\(print64)"), .failure(.noAddress))
        XCTAssertEqual(PairingLink.parse("upgrade://pair?a=http://1.2.3.4:8000&c=481205&f=\(print64)"),
                       .failure(.noAddress))
        XCTAssertEqual(PairingLink.parse("upgrade://pair?a=https://1.2.3.4:8443&f=\(print64)"), .failure(.noCode))
        XCTAssertEqual(PairingLink.parse("upgrade://pair?a=https://1.2.3.4:8443&c=481205"),
                       .failure(.badFingerprint))
        XCTAssertEqual(PairingLink.parse("upgrade://pair?a=https://1.2.3.4:8443&c=481205&f=abc123"),
                       .failure(.badFingerprint))
    }

    func testACodeIsTidied() {
        XCTAssertEqual(PairingCode.tidy(" 481 205 "), "481205")
        XCTAssertEqual(PairingCode.tidy("481-205"), "481205")
    }

    // MARK: Fingerprints

    func testFingerprintsCompareHoweverTheyAreWritten() {
        let spaced = Fingerprint.grouped(print64).joined(separator: " ")
        XCTAssertTrue(Fingerprint.matches(print64, print64.uppercased()))
        XCTAssertTrue(Fingerprint.matches(print64, spaced))
        XCTAssertFalse(Fingerprint.matches(print64, String(print64.dropLast()) + "0"))
        XCTAssertFalse(Fingerprint.matches(print64, ""))
        XCTAssertFalse(Fingerprint.matches("", ""))
        XCTAssertFalse(Fingerprint.matches(String(print64.dropLast(2)), String(print64.dropLast(2))))
    }

    func testAFingerprintMustBeSixtyFourHexDigits() {
        XCTAssertEqual(Fingerprint.normalise(print64.uppercased()), print64)
        XCTAssertNil(Fingerprint.normalise(String(print64.dropLast()) + "g"))
        XCTAssertNil(Fingerprint.normalise(String(print64.dropLast()) + "\u{FF13}"))
        XCTAssertNil(Fingerprint.normalise(print64 + "00"))
    }

    func testHexAndGroups() {
        XCTAssertEqual(Fingerprint.hex([0x00, 0x0f, 0xa5, 0xff]), "000fa5ff")
        XCTAssertEqual(Fingerprint.hex(Data([0xde, 0xad])), "dead")
        let groups = Fingerprint.grouped(print64)
        XCTAssertEqual(groups.count, 16)
        XCTAssertEqual(groups.first, "3fa9")
        XCTAssertEqual(groups.last, "4e5f")
        XCTAssertEqual(groups.joined(), print64)
    }

    // MARK: Saved connections

    func testASavedConnectionTriesTheAddressThatWorkedFirst() {
        var connection = SavedConnection(id: "1", kind: .paired, name: "DESK",
                                         addresses: ["https://a:1", "https://b:1", "https://c:1"],
                                         fingerprint: print64)
        XCTAssertEqual(connection.addressesToTry, ["https://a:1", "https://b:1", "https://c:1"])
        connection.lastGoodAddress = "https://c:1"
        XCTAssertEqual(connection.addressesToTry, ["https://c:1", "https://a:1", "https://b:1"])
        connection.lastGoodAddress = "https://gone:1"
        XCTAssertEqual(connection.addressesToTry, ["https://a:1", "https://b:1", "https://c:1"])
    }

    func testSavedConnectionsSurviveSaving() {
        let connections = [
            SavedConnection(id: "1", kind: .paired, name: "DESK", addresses: ["https://192.168.1.20:8443"],
                            fingerprint: print64, deviceID: "d-9", lastGoodAddress: "https://192.168.1.20:8443",
                            listensForWakeWord: true),
            SavedConnection(id: "2", kind: .hosted, name: "upgrade.example.com",
                            addresses: ["https://upgrade.example.com"], email: "sam@example.com"),
        ]
        guard let data = SavedConnection.encode(connections) else { return XCTFail("did not encode") }
        XCTAssertEqual(SavedConnection.decode(data), connections)
        XCTAssertEqual(SavedConnection.decode(Data("nonsense".utf8)), [])
    }

    func testSavedConnectionsHoldNoSecret() {
        let connection = SavedConnection(id: "1", kind: .paired, name: "DESK", addresses: ["https://a:1"])
        let text = String(data: SavedConnection.encode([connection]) ?? Data(), encoding: .utf8) ?? ""
        XCTAssertFalse(text.contains("token"))
        XCTAssertFalse(text.contains("password"))
    }

    // MARK: Reconnecting

    func testBackoffDoublesUpToTheCap() {
        var backoff = Backoff()
        XCTAssertEqual((0..<7).map { _ in backoff.next() }, [1, 2, 4, 8, 15, 15, 15])
        backoff.reset()
        XCTAssertEqual(backoff.next(), 1)
        // It never overflows, however long the phone is offline.
        for _ in 0..<10_000 { _ = backoff.next() }
        XCTAssertEqual(backoff.next(), 15)
    }

    // MARK: Login tokens

    private func makeToken(payload: String) -> String {
        func encode(_ text: String) -> String {
            Data(text.utf8).base64EncodedString()
                .replacingOccurrences(of: "+", with: "-")
                .replacingOccurrences(of: "/", with: "_")
                .replacingOccurrences(of: "=", with: "")
        }
        return encode(#"{"alg":"HS256","typ":"JWT"}"#) + "." + encode(payload) + ".signature"
    }

    func testALoginTokensExpiryIsRead() {
        let token = makeToken(payload: #"{"_id":"u1","exp":1800000000.5,"iat":1799998200.5}"#)
        XCTAssertEqual(LoginToken.expiry(of: token), Date(timeIntervalSince1970: 1800000000.5))
        XCTAssertFalse(LoginToken.isExpired(token, now: Date(timeIntervalSince1970: 1799999000)))
        // Within a minute of running out counts as run out.
        XCTAssertTrue(LoginToken.isExpired(token, now: Date(timeIntervalSince1970: 1799999970)))
        XCTAssertTrue(LoginToken.isExpired(token, now: Date(timeIntervalSince1970: 1800000100)))
    }

    func testATokenWithNoReadableExpiryIsLeftToTheServer() {
        XCTAssertNil(LoginToken.expiry(of: "not-a-token"))
        XCTAssertNil(LoginToken.expiry(of: makeToken(payload: #"{"_id":"u1"}"#)))
        XCTAssertNil(LoginToken.expiry(of: "a.%%%.c"))
        XCTAssertFalse(LoginToken.isExpired("not-a-token"))
    }
}
