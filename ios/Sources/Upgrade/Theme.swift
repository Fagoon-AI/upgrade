#if canImport(UIKit)
import SwiftUI
import UpgradeKit

/// The app's colours: the orb's cyan and violet on near-black.
enum Theme {
    static let ink = Color(OrbPalette.ink)
    static let cyan = Color(OrbPalette.cyan)
    static let violet = Color(OrbPalette.violet)
    static let mist = Color(OrbPalette.mist)
    static let white = Color(OrbPalette.white)
    /// A raised surface: a card, a field.
    static let panel = Color.white.opacity(0.06)
    /// The outline of a raised surface.
    static let line = Color.white.opacity(0.12)
    static let danger = Color(red: 1.0, green: 0.42, blue: 0.47)
    static let good = Color(red: 0.36, green: 0.9, blue: 0.66)

    /// Cyan to violet, left to right: the one gradient the app uses.
    static let accent = LinearGradient(colors: [cyan, violet], startPoint: .leading, endPoint: .trailing)
}

extension Color {
    init(_ color: OrbColor, opacity: Double = 1) {
        self.init(red: color.red, green: color.green, blue: color.blue, opacity: opacity)
    }
}

/// The near-black backdrop with a faint glow where the orb sits.
struct Backdrop: View {
    var glow: Color = Theme.violet

    var body: some View {
        ZStack {
            Theme.ink
            RadialGradient(colors: [glow.opacity(0.22), Color.clear], center: .center, startRadius: 10,
                           endRadius: 420)
            LinearGradient(colors: [Theme.cyan.opacity(0.07), Color.clear], startPoint: .top,
                           endPoint: .center)
        }
        .ignoresSafeArea()
    }
}

/// A card: a raised surface with a hairline border.
struct Card<Content: View>: View {
    let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        content
            .padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.panel)
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(Theme.line, lineWidth: 1))
    }
}

/// The main button: the accent gradient, full width.
struct AccentButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline)
            .foregroundColor(.black)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity)
            .background(Theme.accent)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .opacity(configuration.isPressed ? 0.75 : 1)
    }
}

/// A quieter button: an outline.
struct OutlineButtonStyle: ButtonStyle {
    var tint: Color = Theme.white

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline)
            .foregroundColor(tint)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity)
            .background(Theme.panel)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.line, lineWidth: 1))
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

/// A text field that matches the cards.
struct FieldStyle: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 14)
            .padding(.vertical, 12)
            .background(Theme.panel)
            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(Theme.line, lineWidth: 1))
            .foregroundColor(Theme.white)
    }
}

extension View {
    func fieldStyle() -> some View {
        modifier(FieldStyle())
    }
}
#endif
