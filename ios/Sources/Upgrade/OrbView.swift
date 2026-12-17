#if canImport(UIKit)
import SwiftUI
import UpgradeKit

/// What the orb carries from one frame to the next. A plain object that the
/// drawing code updates; nothing in it is published, so a new frame redraws
/// the orb and nothing else.
final class OrbAnimator {
    struct Frame {
        var style: OrbStyle
        /// Turns made so far: where the particles and the sweep are.
        var turns: Double
        /// Where the breath is, in cycles.
        var phase: Double
        var time: Double
        /// How loud the voice is, 0...1, smoothed.
        var level: Double
    }

    private var style = OrbStyle.style(for: .off)
    private var last: Date?
    private var turns: Double = 0
    private var phase: Double = 0
    private var time: Double = 0
    private var follower = LevelFollower()

    func frame(at date: Date, mood: OrbMood, level: Double) -> Frame {
        var dt: Double = 0
        if let last = last {
            dt = max(0, min(0.1, date.timeIntervalSince(last)))
        }
        last = date
        style = style.eased(toward: OrbStyle.style(for: mood), dt: dt)
        turns += style.spin * dt
        phase += style.breathRate * dt
        time += dt
        let heard = follower.update(target: level, dt: dt)
        return Frame(style: style, turns: turns, phase: phase, time: time, level: heard)
    }
}

/// The assistant: a body of light that breathes on standby, moves with the
/// voice while it listens or speaks, turns while it thinks, and sends out
/// rings while it works.
struct OrbView: View {
    let mood: OrbMood
    let meter: LevelMeter

    @State private var animator = OrbAnimator()

    var body: some View {
        TimelineView(.animation) { timeline in
            Canvas { context, size in
                let level = max(meter.mic, meter.playback)
                let frame = animator.frame(at: timeline.date, mood: mood, level: level)
                OrbPainter.draw(frame, in: &context, size: size)
            }
        }
        .accessibilityHidden(true)
    }
}

/// Draws one frame of the orb. Lengths are in units of the body's radius:
/// the particles orbit out to about 1.5 of them.
enum OrbPainter {
    private static let segments = 96
    private static let particles = 28
    private static let rings = 3

    static func draw(_ frame: OrbAnimator.Frame, in context: inout GraphicsContext, size: CGSize) {
        let style = frame.style
        let cx = Double(size.width) / 2
        let cy = Double(size.height) / 2
        let unit = Double(min(size.width, size.height)) / 2 / 1.55
        guard unit > 1 else { return }

        let tint = Color(style.tint)
        let core = Color(OrbPalette.white)
        let violet = Color(OrbPalette.violet)
        let radius = unit * OrbMath.breath(phase: frame.phase, depth: style.breathDepth)

        // The light it throws around itself.
        let reach = unit * 1.5
        let halo = Gradient(colors: [tint.opacity(0.40 * style.energy), tint.opacity(0.10 * style.energy), Color.clear])
        context.fill(circle(cx, cy, reach),
                     with: .radialGradient(halo, center: CGPoint(x: cx, y: cy), startRadius: CGFloat(unit * 0.5),
                                           endRadius: CGFloat(reach)))

        // Rings going out while it works.
        if style.ripple > 0.01 {
            for index in 0..<rings {
                let ring = OrbMath.ripple(index, of: rings, time: frame.time)
                context.stroke(circle(cx, cy, unit * ring.radius),
                               with: .color(tint.opacity(0.55 * ring.alpha * style.ripple)), lineWidth: 1.5)
            }
        }

        // The body: a circle whose edge moves with the voice.
        var body = Path()
        for index in 0...segments {
            let angle = Double(index) / Double(segments) * 2 * Double.pi
            let reachHere = radius * OrbMath.wave(angle: angle, time: frame.time, level: frame.level,
                                                  react: style.react)
            let point = CGPoint(x: cx + cos(angle) * reachHere, y: cy + sin(angle) * reachHere)
            if index == 0 {
                body.move(to: point)
            } else {
                body.addLine(to: point)
            }
        }
        body.closeSubpath()

        // A soft copy behind it, so the edge glows.
        context.drawLayer { layer in
            layer.addFilter(.blur(radius: CGFloat(unit * 0.14)))
            layer.fill(body, with: .color(tint.opacity(0.45 * style.energy)))
        }

        let surface = Gradient(stops: [
            Gradient.Stop(color: core.opacity(0.95 * style.energy), location: 0),
            Gradient.Stop(color: tint.opacity(0.85 * style.energy), location: 0.36),
            Gradient.Stop(color: violet.opacity(0.40 * style.energy), location: 0.78),
            Gradient.Stop(color: tint.opacity(0.10), location: 1),
        ])
        let light = CGPoint(x: cx - radius * 0.16, y: cy - radius * 0.2)
        context.fill(body, with: .radialGradient(surface, center: light, startRadius: 0,
                                                 endRadius: CGFloat(radius * 1.15)))
        context.stroke(body, with: .color(tint.opacity(0.45 + 0.4 * style.energy)), lineWidth: 1.2)

        // A light going round while it thinks.
        if style.sweep > 0.01 {
            let start = frame.turns * 2 * Double.pi * 3
            var arc = Path()
            arc.addArc(center: CGPoint(x: cx, y: cy), radius: CGFloat(radius * 1.12),
                       startAngle: Angle(radians: start), endAngle: Angle(radians: start + 1.5), clockwise: false)
            context.stroke(arc, with: .color(core.opacity(0.75 * style.sweep)),
                           style: StrokeStyle(lineWidth: 2.2, lineCap: .round))
        }

        // The dust in orbit.
        for index in 0..<particles {
            let dot = OrbMath.particle(index, of: particles, turns: frame.turns, time: frame.time)
            let dotRadius = max(0.6, unit * dot.size)
            context.fill(circle(cx + dot.x * unit, cy + dot.y * unit, dotRadius),
                         with: .color(tint.opacity(dot.alpha * style.energy)))
        }
    }

    private static func circle(_ x: Double, _ y: Double, _ radius: Double) -> Path {
        Path(ellipseIn: CGRect(x: x - radius, y: y - radius, width: radius * 2, height: radius * 2))
    }
}
#endif
