// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "FRIDAY",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "FRIDAY"),
        .testTarget(name: "FRIDAYTests", dependencies: ["FRIDAY"]),
    ]
)
