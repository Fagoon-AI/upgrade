#if canImport(UIKit)
import UIKit

/// Light taps that go with what the assistant does.
@MainActor
enum Haptics {
    /// The orb was touched.
    static func touch() {
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
    }

    /// The assistant started listening.
    static func listening() {
        UIImpactFeedbackGenerator(style: .soft).impactOccurred()
    }

    /// The assistant asks for a yes or no.
    static func question() {
        UINotificationFeedbackGenerator().notificationOccurred(.warning)
    }

    static func success() {
        UINotificationFeedbackGenerator().notificationOccurred(.success)
    }

    static func failure() {
        UINotificationFeedbackGenerator().notificationOccurred(.error)
    }
}
#endif
