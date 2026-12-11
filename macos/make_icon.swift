import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: make_icon <output.icns>\n", stderr)
    exit(1)
}

let outputURL = URL(fileURLWithPath: CommandLine.arguments[1])

// Standard macOS ICNS PNG-backed icon types
let specs: [(String, Int)] = [
    ("icp4", 16),
    ("icp5", 32),
    ("icp6", 64),
    ("ic07", 128),
    ("ic08", 256),
    ("ic09", 512),
    ("ic10", 1024),
    ("ic11", 32),
    ("ic12", 64),
    ("ic13", 256),
    ("ic14", 512),
]

func roundedRectPath(_ rect: CGRect, radius: CGFloat) -> CGPath {
    CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

func renderPNG(size: Int) throws -> Data {
    let s = CGFloat(size)
    let colorSpace = CGColorSpaceCreateDeviceRGB()
    let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue
    guard let ctx = CGContext(
        data: nil,
        width: size,
        height: size,
        bitsPerComponent: 8,
        bytesPerRow: 0,
        space: colorSpace,
        bitmapInfo: bitmapInfo
    ) else {
        throw NSError(domain: "make_icon", code: 1)
    }

    let bgRect = CGRect(x: s * 0.06, y: s * 0.06, width: s * 0.88, height: s * 0.88)
    let bgPath = roundedRectPath(bgRect, radius: s * 0.22)

    ctx.saveGState()
    ctx.addPath(bgPath)
    ctx.clip()
    let colors = [
        CGColor(colorSpace: colorSpace, components: [0.15, 0.15, 0.17, 1.0])!,
        CGColor(colorSpace: colorSpace, components: [0.08, 0.08, 0.09, 1.0])!,
    ] as CFArray
    if let grad = CGGradient(colorsSpace: colorSpace, colors: colors, locations: [0.0, 1.0]) {
        ctx.drawLinearGradient(
            grad,
            start: CGPoint(x: bgRect.minX, y: bgRect.maxY),
            end: CGPoint(x: bgRect.maxX, y: bgRect.minY),
            options: []
        )
    }
    ctx.restoreGState()

    ctx.saveGState()
    ctx.addPath(bgPath)
    ctx.setStrokeColor(CGColor(colorSpace: colorSpace, components: [1, 1, 1, 0.22])!)
    ctx.setLineWidth(max(1.0, s * 0.015))
    ctx.strokePath()
    ctx.restoreGState()

    ctx.setFillColor(CGColor(colorSpace: colorSpace, components: [1, 1, 1, 0.96])!)
    let barH = s * 0.095
    let barR = barH / 2.0
    let bars: [(CGFloat, CGFloat)] = [
        (0.56, 0.62),
        (0.40, 0.45),
        (0.24, 0.28),
    ]
    for (wRatio, yRatio) in bars {
        let w = s * wRatio
        let x = (s - w) / 2.0
        let y = s * yRatio
        ctx.addPath(roundedRectPath(CGRect(x: x, y: y, width: w, height: barH), radius: barR))
        ctx.fillPath()
    }

    let out = NSMutableData()
    guard let image = ctx.makeImage(),
          let dest = CGImageDestinationCreateWithData(out as CFMutableData, UTType.png.identifier as CFString, 1, nil) else {
        throw NSError(domain: "make_icon", code: 2)
    }
    CGImageDestinationAddImage(dest, image, nil)
    guard CGImageDestinationFinalize(dest) else {
        throw NSError(domain: "make_icon", code: 3)
    }
    return out as Data
}

func appendUInt32BE(_ data: inout Data, _ val: UInt32) {
    var be = val.bigEndian
    withUnsafeBytes(of: &be) { data.append(contentsOf: $0) }
}

var body = Data()
var pngCache: [Int: Data] = [:]
for (code, px) in specs {
    let png = try pngCache[px] ?? {
        let d = try renderPNG(size: px)
        pngCache[px] = d
        return d
    }()
    body.append(code.data(using: .ascii)!)
    appendUInt32BE(&body, UInt32(8 + png.count))
    body.append(png)
}

var icns = Data("icns".utf8)
appendUInt32BE(&icns, UInt32(8 + body.count))
icns.append(body)

try FileManager.default.createDirectory(at: outputURL.deletingLastPathComponent(), withIntermediateDirectories: true)
try icns.write(to: outputURL)
