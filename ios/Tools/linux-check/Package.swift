// swift-tools-version: 5.9

import PackageDescription

// Not part of the app. check.sh copies this file, the stand-ins in Stubs/ and
// the app's sources into a scratch folder and builds them there, so that the
// Swift compiler on Linux can type-check the app without Apple's frameworks.
let package = Package(
    name: "LinuxCheck",
    targets: [
        .target(name: "UpgradeKit"),
        .target(name: "UIKit"),
        .target(name: "SwiftUI", dependencies: ["UIKit"]),
        .target(name: "Security"),
        .target(name: "CryptoKit"),
        .target(name: "AVFoundation", dependencies: ["UIKit"]),
        .target(name: "App", dependencies: ["UpgradeKit", "SwiftUI", "UIKit", "Security", "CryptoKit", "AVFoundation"]),
    ],
    swiftLanguageVersions: [.v5]
)
