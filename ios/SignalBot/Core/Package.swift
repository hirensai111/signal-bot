// swift-tools-version: 6.0
import PackageDescription

// Data, money formatting and screen logic for the Signal Bot app. No UI, so it builds
// and tests on Linux too: `swift test` in this folder.
let package = Package(
    name: "SignalCore",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "SignalCore", targets: ["SignalCore"])],
    targets: [
        .target(name: "SignalCore", swiftSettings: [.swiftLanguageMode(.v5)]),
        .testTarget(
            name: "SignalCoreTests",
            dependencies: ["SignalCore"],
            resources: [.copy("Fixtures")],
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
