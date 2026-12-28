// Generate the local bundle icon at the standard macOS resolutions.
import AppKit

let folder = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
for size in [16, 32, 128, 256, 512] {
    for scale in 1...2 {
        let pixels = size * scale
        let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                     bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                     isPlanar: false, colorSpaceName: .deviceRGB,
                                     bytesPerRow: 0, bitsPerPixel: 0)!
        let context = NSGraphicsContext(bitmapImageRep: image)!.cgContext
        let ratio = CGFloat(pixels) / 1024
        context.scaleBy(x: ratio, y: ratio)
        let tile = CGPath(roundedRect: CGRect(x: 100, y: 100, width: 824, height: 824),
                          cornerWidth: 188, cornerHeight: 188, transform: nil)
        context.addPath(tile)
        context.clip()
        let colors = [CGColor(red: 0.12, green: 0.24, blue: 0.29, alpha: 1),
                      CGColor(red: 0.025, green: 0.06, blue: 0.12, alpha: 1)]
        let gradient = CGGradient(colorsSpace: CGColorSpaceCreateDeviceRGB(),
                                  colors: colors as CFArray, locations: [0, 1])!
        context.drawLinearGradient(gradient, start: CGPoint(x: 200, y: 924),
                                   end: CGPoint(x: 824, y: 100), options: [.drawsBeforeStartLocation,
                                                                          .drawsAfterEndLocation])
        context.setFillColor(CGColor(red: 0.54, green: 0.98, blue: 0.84, alpha: 1))
        context.addLines(between: [CGPoint(x: 340, y: 752), CGPoint(x: 780, y: 752),
                                   CGPoint(x: 706, y: 646), CGPoint(x: 340, y: 646)])
        context.fillPath()
        context.setFillColor(CGColor(gray: 1, alpha: 1))
        context.addLines(between: [CGPoint(x: 340, y: 566), CGPoint(x: 650, y: 566),
                                   CGPoint(x: 576, y: 460), CGPoint(x: 450, y: 460),
                                   CGPoint(x: 450, y: 306), CGPoint(x: 340, y: 230)])
        context.fillPath()
        let suffix = scale == 2 ? "@2x" : ""
        let file = folder.appendingPathComponent("icon_\(size)x\(size)\(suffix).png")
        try image.representation(using: .png, properties: [:])!.write(to: file)
    }
}
