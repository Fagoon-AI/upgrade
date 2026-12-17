// Stand-in for the Security names the app uses. Part of the Linux check.
import Foundation

public final class SecTrust {}
public final class SecCertificate {}

public func SecTrustCopyCertificateChain(_ trust: SecTrust) -> [SecCertificate]? { nil }
public func SecCertificateCopyData(_ certificate: SecCertificate) -> Data { Data() }
