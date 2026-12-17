// Stand-in for the UIKit names the app uses.
@_exported import Foundation

@MainActor
public final class UIDevice {
    public static let current = UIDevice()
    public var name: String { "iPhone" }
}

@MainActor
public final class UIImpactFeedbackGenerator {
    public enum FeedbackStyle { case light, medium, heavy, soft, rigid }
    public init(style: FeedbackStyle) {}
    public func prepare() {}
    public func impactOccurred() {}
}

@MainActor
public final class UINotificationFeedbackGenerator {
    public enum FeedbackType { case success, warning, error }
    public init() {}
    public func prepare() {}
    public func notificationOccurred(_ type: FeedbackType) {}
}

public enum UIKeyboardType: Int {
    case `default`, asciiCapable, numbersAndPunctuation, URL, numberPad, phonePad, namePhonePad, emailAddress
    case decimalPad, twitter, webSearch, asciiCapableNumberPad
}

public struct UITextContentType: Equatable {
    public static let username = UITextContentType(), password = UITextContentType()
    public static let emailAddress = UITextContentType(), URL = UITextContentType()
    public static let oneTimeCode = UITextContentType(), name = UITextContentType()
}

open class UIColor: NSObject {
    public static let black = UIColor(), white = UIColor(), clear = UIColor()
}

open class CALayer: NSObject {
    public override init() {}
    public var frame: CGRect = .zero
    public var bounds: CGRect = .zero
    public func addSublayer(_ layer: CALayer) {}
    public func removeFromSuperlayer() {}
}

@MainActor
open class UIView: NSObject {
    public var backgroundColor: UIColor?
    public var bounds: CGRect { .zero }
    public var frame: CGRect = .zero
    public var layer: CALayer { CALayer() }
}

@MainActor
open class UIViewController: NSObject {
    public override init() {}
    public var view: UIView! { UIView() }
    open func viewDidLoad() {}
    open func viewDidLayoutSubviews() {}
    open func viewWillAppear(_ animated: Bool) {}
    open func viewDidAppear(_ animated: Bool) {}
    open func viewWillDisappear(_ animated: Bool) {}
    open func viewDidDisappear(_ animated: Bool) {}
}

@MainActor
open class UIApplication: NSObject {
    public struct OpenExternalURLOptionsKey: Hashable {}
    public static let shared = UIApplication()
    public nonisolated static let openSettingsURLString = "app-settings:"
    public func open(_ url: URL, options: [OpenExternalURLOptionsKey: Any] = [:],
                     completionHandler completion: (@MainActor @Sendable (Bool) -> Void)? = nil) {}
    public func canOpenURL(_ url: URL) -> Bool { true }
}
