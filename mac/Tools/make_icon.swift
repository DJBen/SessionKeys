// Draws the SessionKeys app icon: the pad itself, two lit keys beside a screen.
//
//     swift Tools/make_icon.swift SessionKeys/Resources/Assets.xcassets/AppIcon.appiconset
//
// Writes every size macOS asks for, plus the Contents.json that lists them.
import AppKit
import CoreGraphics
import Foundation

let outputFolder = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "."

func colour(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
}

func rounded(_ rect: CGRect, _ radius: CGFloat) -> CGPath {
    CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

func gradient(_ context: CGContext, in path: CGPath, top: UInt32, bottom: UInt32) {
    context.saveGState()
    context.addPath(path)
    context.clip()
    let colours = [colour(top), colour(bottom)] as CFArray
    let space = CGColorSpaceCreateDeviceRGB()
    let box = path.boundingBox
    if let fill = CGGradient(colorsSpace: space, colors: colours, locations: [0, 1]) {
        context.drawLinearGradient(fill, start: CGPoint(x: box.midX, y: box.maxY),
                                   end: CGPoint(x: box.midX, y: box.minY), options: [])
    }
    context.restoreGState()
}

/// Everything is laid out on a 1024 grid with y pointing up.
func draw(_ context: CGContext) {
    // The tile.
    let tile = rounded(CGRect(x: 100, y: 100, width: 824, height: 824), 186)
    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -10), blur: 24, color: colour(0x000000, 0.35))
    context.addPath(tile)
    context.setFillColor(colour(0x1A1440))
    context.fillPath()
    context.restoreGState()
    gradient(context, in: tile, top: 0x3A2A8C, bottom: 0x120E2E)

    // A soft glow behind the pad.
    context.saveGState()
    context.addPath(tile)
    context.clip()
    let space = CGColorSpaceCreateDeviceRGB()
    if let glow = CGGradient(colorsSpace: space, colors: [colour(0x8F66F2, 0.55), colour(0x8F66F2, 0)] as CFArray,
                             locations: [0, 1]) {
        context.drawRadialGradient(glow, startCenter: CGPoint(x: 512, y: 520), startRadius: 0,
                                   endCenter: CGPoint(x: 512, y: 520), endRadius: 430, options: [])
    }
    context.restoreGState()

    // The pad is drawn a little larger than its layout numbers, about the centre.
    context.translateBy(x: 512, y: 512)
    context.scaleBy(x: 1.1, y: 1.1)
    context.translateBy(x: -512, y: -512)

    // The pad's body.
    let body = rounded(CGRect(x: 172, y: 322, width: 680, height: 380), 56)
    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -22), blur: 40, color: colour(0x000000, 0.55))
    context.addPath(body)
    context.setFillColor(colour(0x22232B))
    context.fillPath()
    context.restoreGState()
    gradient(context, in: body, top: 0x3A3C48, bottom: 0x1D1E26)
    context.addPath(rounded(CGRect(x: 172, y: 322, width: 680, height: 380).insetBy(dx: 2, dy: 2), 54))
    context.setStrokeColor(colour(0xFFFFFF, 0.10))
    context.setLineWidth(4)
    context.strokePath()

    // The screen.
    let screenRect = CGRect(x: 400, y: 362, width: 412, height: 300)
    let screen = rounded(screenRect, 26)
    context.addPath(screen)
    context.setFillColor(colour(0x07080C))
    context.fillPath()
    context.saveGState()
    context.addPath(screen)
    context.clip()
    context.setFillColor(colour(0x7A56F0))                      // the status band
    context.fill(CGRect(x: screenRect.minX, y: screenRect.maxY - 62, width: screenRect.width, height: 62))
    context.restoreGState()
    func bar(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat, _ hex: UInt32, _ alpha: CGFloat) {
        context.addPath(rounded(CGRect(x: x, y: y, width: width, height: height), height / 2))
        context.setFillColor(colour(hex, alpha))
        context.fillPath()
    }
    bar(430, 613, 150, 22, 0xFFFFFF, 0.95)                      // words in the band
    bar(430, 528, 300, 30, 0xFFFFFF, 0.92)                      // the session's title
    bar(430, 482, 210, 22, 0xFFFFFF, 0.45)
    bar(430, 412, 352, 18, 0xFFFFFF, 0.14)                      // the progress track
    bar(430, 412, 190, 18, 0x4D8DFF, 1)

    // Two keys, stacked on the left, each with its light on.
    func key(_ y: CGFloat, _ light: UInt32, _ dark: UInt32) {
        let well = CGRect(x: 212, y: y, width: 150, height: 140)
        context.addPath(rounded(well, 30))
        context.setFillColor(colour(0x101116))
        context.fillPath()
        let cap = rounded(well.insetBy(dx: 13, dy: 13), 22)
        context.saveGState()
        context.setShadow(offset: .zero, blur: 34, color: colour(light, 0.9))
        context.addPath(cap)
        context.setFillColor(colour(light))
        context.fillPath()
        context.restoreGState()
        gradient(context, in: cap, top: light, bottom: dark)
        // A highlight along the top of the cap.
        context.addPath(rounded(CGRect(x: well.minX + 27, y: well.maxY - 45, width: well.width - 54, height: 14), 7))
        context.setFillColor(colour(0xFFFFFF, 0.38))
        context.fillPath()
    }
    key(522, 0xFF5C8A, 0xD81E5B)        // talk
    key(362, 0xFFC247, 0xE08A00)        // jump
}

func render(_ pixels: Int) -> Data? {
    let space = CGColorSpaceCreateDeviceRGB()
    guard let context = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
        return nil
    }
    context.interpolationQuality = .high
    context.scaleBy(x: CGFloat(pixels) / 1024, y: CGFloat(pixels) / 1024)
    draw(context)
    guard let image = context.makeImage() else { return nil }
    return NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])
}

var images: [[String: String]] = []
for (points, scale) in [(16, 1), (16, 2), (32, 1), (32, 2), (128, 1), (128, 2), (256, 1), (256, 2), (512, 1), (512, 2)] {
    let name = "icon_\(points)x\(points)\(scale == 2 ? "@2x" : "").png"
    guard let data = render(points * scale) else { fatalError("could not draw \(name)") }
    try data.write(to: URL(fileURLWithPath: outputFolder + "/" + name))
    images.append(["idiom": "mac", "size": "\(points)x\(points)", "scale": "\(scale)x", "filename": name])
}
let contents: [String: Any] = ["images": images, "info": ["author": "xcode", "version": 1]]
try JSONSerialization.data(withJSONObject: contents, options: [.prettyPrinted, .sortedKeys])
    .write(to: URL(fileURLWithPath: outputFolder + "/Contents.json"))
print("wrote \(images.count) sizes to \(outputFolder)")
