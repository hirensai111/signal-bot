// swift-tools-version: 6.0
import PackageDescription

// Built with xtool (https://xtool.sh) on Linux/WSL: `xtool dev build -c release --ipa`.
let package = Package(
    name: "SignalBot",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "SignalBot", targets: ["SignalBot"])],
    dependencies: [.package(path: "Core")],
    targets: [
        .target(
            name: "SignalBot",
            dependencies: [.product(name: "SignalCore", package: "Core")],
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
