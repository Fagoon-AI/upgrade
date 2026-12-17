import XCTest
@testable import UpgradeKit

final class OrbMathTests: XCTestCase {
    func testEveryMoodHasAStyleWithinRange() {
        for mood in OrbMood.allCases {
            let style = OrbStyle.style(for: mood)
            for value in [style.energy, style.warmth, style.ripple, style.sweep, style.react] {
                XCTAssertTrue((0...1).contains(value), "\(mood)")
            }
            XCTAssertGreaterThan(style.spin, 0, "\(mood)")
            XCTAssertGreaterThan(style.breathRate, 0, "\(mood)")
            XCTAssertLessThan(style.breathDepth, 0.2, "\(mood)")
        }
    }

    func testTheMoodsLookDifferent() {
        let styles = OrbMood.allCases.map(OrbStyle.style(for:))
        for (index, style) in styles.enumerated() {
            for other in styles[(index + 1)...] {
                XCTAssertNotEqual(style, other)
            }
        }
        XCTAssertLessThan(OrbStyle.style(for: .off).energy, OrbStyle.style(for: .standby).energy)
        XCTAssertEqual(OrbStyle.style(for: .listening).react, 1)
        XCTAssertEqual(OrbStyle.style(for: .speaking).react, 1)
        XCTAssertEqual(OrbStyle.style(for: .thinking).sweep, 1)
        XCTAssertEqual(OrbStyle.style(for: .acting).ripple, 1)
    }

    func testAStyleGlidesToTheNext() {
        let from = OrbStyle.style(for: .standby)
        let to = OrbStyle.style(for: .listening)
        var style = from
        style = style.eased(toward: to, dt: 1.0 / 60)
        XCTAssertGreaterThan(style.energy, from.energy)
        XCTAssertLessThan(style.energy, to.energy)
        for _ in 0..<600 { style = style.eased(toward: to, dt: 1.0 / 60) }
        XCTAssertEqual(style.energy, to.energy, accuracy: 1e-6)
        XCTAssertEqual(style.react, to.react, accuracy: 1e-6)
        XCTAssertEqual(style.warmth, to.warmth, accuracy: 1e-6)
        // No time passing, or a nonsense step, lands on the target.
        XCTAssertEqual(from.eased(toward: to, dt: 0), to)
        XCTAssertEqual(from.eased(toward: to, dt: -1), to)
    }

    func testColoursMix() {
        XCTAssertEqual(OrbPalette.cyan.mixed(with: OrbPalette.violet, 0), OrbPalette.cyan)
        XCTAssertEqual(OrbPalette.cyan.mixed(with: OrbPalette.violet, 1), OrbPalette.violet)
        XCTAssertEqual(OrbPalette.cyan.mixed(with: OrbPalette.violet, 5), OrbPalette.violet)
        let middle = OrbColor(0, 0, 0).mixed(with: OrbColor(1, 0.5, 0), 0.5)
        XCTAssertEqual(middle.red, 0.5, accuracy: 1e-9)
        XCTAssertEqual(middle.green, 0.25, accuracy: 1e-9)
        XCTAssertEqual(OrbStyle.style(for: .listening).tint.blue, OrbPalette.cyan.blue, accuracy: 0.02)
    }

    func testBreathStaysNearOne() {
        for step in 0..<200 {
            let value = OrbMath.breath(phase: Double(step) * 0.013, depth: 0.05)
            XCTAssertTrue((0.95...1.05).contains(value))
        }
        XCTAssertEqual(OrbMath.breath(phase: 0, depth: 0.05), 1, accuracy: 1e-9)
        XCTAssertEqual(OrbMath.breath(phase: 0.25, depth: 0.05), 1.05, accuracy: 1e-9)
    }

    func testTheWaveIsACircleInSilenceAndBoundedWhenLoud() {
        for step in 0..<360 {
            let angle = Double(step) * Double.pi / 180
            let quiet = OrbMath.wave(angle: angle, time: 3.7, level: 0, react: 1)
            XCTAssertEqual(quiet, 1, accuracy: 0.013)
            let loud = OrbMath.wave(angle: angle, time: 3.7, level: 1, react: 1)
            XCTAssertTrue((0.7...1.3).contains(loud))
            // A level out of range is clamped, not amplified.
            XCTAssertEqual(OrbMath.wave(angle: angle, time: 3.7, level: 9, react: 9), loud, accuracy: 1e-12)
            // A mood that does not react ignores the level.
            XCTAssertEqual(OrbMath.wave(angle: angle, time: 3.7, level: 1, react: 0), quiet, accuracy: 1e-12)
        }
    }

    func testTheWaveClosesOnItself() {
        let start = OrbMath.wave(angle: 0, time: 1.2, level: 0.8, react: 1)
        let end = OrbMath.wave(angle: 2 * Double.pi, time: 1.2, level: 0.8, react: 1)
        XCTAssertEqual(start, end, accuracy: 1e-9)
    }

    func testParticlesStayInTheirBand() {
        let count = 28
        for index in 0..<count {
            for step in 0..<50 {
                let particle = OrbMath.particle(index, of: count, turns: Double(step) * 0.37, time: Double(step) * 0.5)
                let distance = (particle.x * particle.x + particle.y * particle.y).squareRoot()
                XCTAssertTrue((1.07...1.5).contains(distance))
                XCTAssertTrue((0.1...0.8).contains(particle.alpha))
                XCTAssertTrue((0.005...0.02).contains(particle.size))
            }
        }
        // The same index at the same moment is the same mote.
        XCTAssertEqual(OrbMath.particle(3, of: count, turns: 1.5, time: 2), OrbMath.particle(3, of: count, turns: 1.5, time: 2))
        XCTAssertNotEqual(OrbMath.particle(3, of: count, turns: 1.5, time: 2), OrbMath.particle(4, of: count, turns: 1.5, time: 2))
        // No division by zero for an empty ring.
        XCTAssertTrue(OrbMath.particle(0, of: 0, turns: 0, time: 0).x.isFinite)
    }

    func testRipplesTravelOutwardAndFade() {
        let early = OrbMath.ripple(0, of: 3, time: 0.1)
        let later = OrbMath.ripple(0, of: 3, time: 1.2)
        XCTAssertLessThan(early.radius, later.radius)
        XCTAssertGreaterThan(early.alpha, later.alpha)
        for index in 0..<3 {
            for step in 0..<100 {
                let ripple = OrbMath.ripple(index, of: 3, time: Double(step) * 0.11)
                XCTAssertTrue((0.62...1.47).contains(ripple.radius))
                XCTAssertTrue((0...1).contains(ripple.alpha))
            }
        }
        // It starts again after one period.
        let first = OrbMath.ripple(1, of: 3, time: 0.5)
        let again = OrbMath.ripple(1, of: 3, time: 0.5 + 2.4)
        XCTAssertEqual(first.radius, again.radius, accuracy: 1e-9)
    }
}
