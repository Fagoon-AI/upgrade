// swift-tools-version: 5.9

import PackageDescription

// Upgrade for iPhone, as an xtool project (https://github.com/xtool-org/xtool).
//
// - UpgradeKit: everything that needs no Apple framework (the Live protocol,
//   the session state, pairing links, audio helpers). It also builds on Linux,
//   so `swift test` checks it without a Mac or a phone.
// - Upgrade: the app (SwiftUI, AVFoundation, Security). Every file in it is
//   wrapped in `#if canImport(UIKit)`, so on Linux and macOS it is an empty
//   module and the package still builds.
//
// The Swift 5 language mode is deliberate: the app talks to audio and network
// callbacks that Swift 6's strict concurrency checking would reject.
let package = Package(
    name: "Upgrade",
    platforms: [
        .iOS(.v16),
        .macOS(.v13),
    ],
    products: [
        // An xtool project has exactly one library product: the app.
        .library(name: "Upgrade", targets: ["Upgrade"]),
    ],
    targets: [
        .target(name: "UpgradeKit"),
        .target(name: "Upgrade", dependencies: ["UpgradeKit"]),
        .testTarget(name: "UpgradeKitTests", dependencies: ["UpgradeKit"]),
    ],
    swiftLanguageVersions: [.v5]
)
