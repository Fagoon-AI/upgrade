import Foundation

// The numbers behind the orb. The drawing itself is in the app (SwiftUI
// Canvas); keeping the arithmetic here means it is compiled and tested
// everywhere.

public struct OrbColor: Equatable {
    public var red: Double
    public var green: Double
    public var blue: Double

    public init(_ red: Double, _ green: Double, _ blue: Double) {
        self.red = red
        self.green = green
        self.blue = blue
    }

    /// `self` at 0, `other` at 1.
    public func mixed(with other: OrbColor, _ amount: Double) -> OrbColor {
        let t = max(0, min(1, amount))
        return OrbColor(red + (other.red - red) * t,
                        green + (other.green - green) * t,
                        blue + (other.blue - blue) * t)
    }
}

public enum OrbPalette {
    public static let cyan = OrbColor(0.13, 0.83, 0.93)
    public static let violet = OrbColor(0.56, 0.36, 0.98)
    public static let white = OrbColor(0.93, 0.98, 1.0)
    /// The background: near-black with a little blue in it.
    public static let ink = OrbColor(0.016, 0.02, 0.043)
    /// Text and outlines that should recede.
    public static let mist = OrbColor(0.58, 0.66, 0.78)
}

/// How the orb moves and glows in one mood. Every field is a plain number so
/// that one style can ease into another.
public struct OrbStyle: Equatable {
    /// Overall brightness, 0...1.
    public var energy: Double
    /// Turns per second of the outer ring.
    public var spin: Double
    /// Breaths per second of the core.
    public var breathRate: Double
    /// How far the core swells with each breath, as a share of its size.
    public var breathDepth: Double
    /// Where the colour sits between cyan (0) and violet (1).
    public var warmth: Double
    /// Rings that travel outward, 0...1 (the assistant is doing something).
    public var ripple: Double
    /// A bright arc that sweeps the ring, 0...1 (the assistant is thinking).
    public var sweep: Double
    /// How much the sound level moves the wave ring, 0...1.
    public var react: Double

    public init(energy: Double, spin: Double, breathRate: Double, breathDepth: Double, warmth: Double,
                ripple: Double, sweep: Double, react: Double) {
        self.energy = energy
        self.spin = spin
        self.breathRate = breathRate
        self.breathDepth = breathDepth
        self.warmth = warmth
        self.ripple = ripple
        self.sweep = sweep
        self.react = react
    }

    public static func style(for mood: OrbMood) -> OrbStyle {
        switch mood {
        case .off:
            return OrbStyle(energy: 0.18, spin: 0.01, breathRate: 0.08, breathDepth: 0.01, warmth: 0.5,
                            ripple: 0, sweep: 0, react: 0)
        case .standby:
            return OrbStyle(energy: 0.55, spin: 0.03, breathRate: 0.16, breathDepth: 0.035, warmth: 0.35,
                            ripple: 0, sweep: 0, react: 0.15)
        case .listening:
            return OrbStyle(energy: 1.0, spin: 0.06, breathRate: 0.3, breathDepth: 0.02, warmth: 0.05,
                            ripple: 0, sweep: 0, react: 1.0)
        case .thinking:
            return OrbStyle(energy: 0.8, spin: 0.22, breathRate: 0.5, breathDepth: 0.03, warmth: 0.75,
                            ripple: 0, sweep: 1.0, react: 0.1)
        case .acting:
            return OrbStyle(energy: 0.9, spin: 0.14, breathRate: 0.6, breathDepth: 0.04, warmth: 0.5,
                            ripple: 1.0, sweep: 0.35, react: 0.1)
        case .speaking:
            return OrbStyle(energy: 1.0, spin: 0.05, breathRate: 0.25, breathDepth: 0.02, warmth: 0.6,
                            ripple: 0, sweep: 0, react: 1.0)
        case .waiting:
            return OrbStyle(energy: 0.85, spin: 0.02, breathRate: 0.9, breathDepth: 0.07, warmth: 0.9,
                            ripple: 0.4, sweep: 0, react: 0)
        }
    }

    /// This style moved toward `target`: most of the way in about `time`
    /// seconds, so a change of mood is a glide and not a jump.
    public func eased(toward target: OrbStyle, dt: Double, time: Double = 0.45) -> OrbStyle {
        guard dt > 0, time > 0 else { return target }
        let t = 1 - exp(-dt / time)
        func mix(_ from: Double, _ to: Double) -> Double { from + (to - from) * t }
        return OrbStyle(energy: mix(energy, target.energy), spin: mix(spin, target.spin),
                        breathRate: mix(breathRate, target.breathRate),
                        breathDepth: mix(breathDepth, target.breathDepth),
                        warmth: mix(warmth, target.warmth), ripple: mix(ripple, target.ripple),
                        sweep: mix(sweep, target.sweep), react: mix(react, target.react))
    }

    /// The main colour of this style.
    public var tint: OrbColor {
        OrbPalette.cyan.mixed(with: OrbPalette.violet, warmth)
    }
}

public enum OrbMath {
    /// The core's size multiplier: 1 at rest, swelling and shrinking.
    /// `phase` is how many breaths have gone by (it grows with time).
    public static func breath(phase: Double, depth: Double) -> Double {
        1 + depth * sin(2 * Double.pi * phase)
    }

    /// The wave ring's radius multiplier at `angle` (radians): a circle that
    /// ripples with the sound level. Always between 1 - 0.3 and 1 + 0.3.
    public static func wave(angle: Double, time: Double, level: Double, react: Double) -> Double {
        let loudness = max(0, min(1, level)) * max(0, min(1, react))
        let slow = sin(angle * 3 + time * 1.7)
        let mid = sin(angle * 5 - time * 2.9 + 1.3)
        let fast = sin(angle * 9 + time * 4.3 + 0.4)
        let shape = slow * 0.5 + mid * 0.3 + fast * 0.2
        let idle = 0.012 * sin(angle * 4 + time * 0.8)
        return 1 + idle + shape * loudness * 0.26
    }

    public struct Particle: Equatable {
        /// Position on the unit circle's plane: (0, 0) is the centre, 1 is
        /// the orb's nominal radius.
        public var x: Double
        public var y: Double
        /// Radius of the dot, in the same units.
        public var size: Double
        public var alpha: Double
    }

    /// One of the motes that circle the orb. The same index always follows
    /// the same path; `turns` is how far the ring has turned (it grows with
    /// time), `time` moves the twinkle.
    public static func particle(_ index: Int, of count: Int, turns: Double, time: Double) -> Particle {
        let seed = Double(index) * 0.618_033_988_75
        let unit = seed - seed.rounded(.down)
        let lane = Double(index % 3)
        let orbit = 1.08 + unit * 0.34 + lane * 0.03
        let direction: Double = index % 2 == 0 ? 1 : -1
        let speed = 0.6 + unit * 0.9
        let start = Double(index) / Double(max(1, count)) * 2 * Double.pi
        let angle = start + direction * turns * speed * 2 * Double.pi
        let twinkle = 0.5 + 0.5 * sin(time * (1.1 + unit * 2) + seed * 12)
        return Particle(x: cos(angle) * orbit, y: sin(angle) * orbit,
                        size: 0.006 + unit * 0.012, alpha: 0.15 + 0.6 * twinkle)
    }

    public struct Ripple: Equatable {
        /// Radius multiplier: grows from the core outward.
        public var radius: Double
        /// 1 when the ring leaves the core, 0 when it has faded.
        public var alpha: Double
    }

    /// One of `count` rings that travel outward, evenly spaced in time.
    public static func ripple(_ index: Int, of count: Int, time: Double, period: Double = 2.4) -> Ripple {
        let offset = Double(index) / Double(max(1, count))
        let raw = time / period + offset
        let progress = raw - raw.rounded(.down)
        return Ripple(radius: 0.62 + progress * 0.85, alpha: (1 - progress) * (1 - progress))
    }
}
