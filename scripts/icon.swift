// Draw the same five strokes as ui/brand.svg at native Finder icon sizes.
import AppKit

let directory = URL(fileURLWithPath: CommandLine.arguments[1])
for size in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixel = size * scale
        let bounds = CGFloat(pixel)
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixel, pixelsHigh: pixel,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        let context = NSGraphicsContext(bitmapImageRep: bitmap)!
        NSGraphicsContext.current = context
        let pad = bounds * 0.09
        let unit = (bounds - 2*pad)/40
        let rounded = NSBezierPath(roundedRect: NSRect(x: pad, y: pad, width: unit*40, height: unit*40),
                                    xRadius: unit*9.5, yRadius: unit*9.5)
        NSColor(srgbRed: 0.07, green: 0.35, blue: 0.27, alpha: 1).setFill()
        rounded.fill()
        let gradient = NSGradient(starting: NSColor(white: 0.1, alpha: 0.15),
                                  ending: NSColor(white: 1, alpha: 0.06))
        gradient?.draw(in: rounded, angle: 90)
        let marks = NSBezierPath()
        marks.lineCapStyle = .round
        marks.lineWidth = 3.3 * unit
        for (i, height) in [5,16,24,12,4].enumerated() {
            let x = pad + (9 + 5.5 * CGFloat(i)) * unit
            let half = CGFloat(height) * unit / 2
            marks.move(to: CGPoint(x:x, y:bounds/2 - half))
            marks.line(to: CGPoint(x:x, y:bounds/2 + half))
        }
        NSColor(srgbRed: 0.98, green: 0.995, blue: 0.97, alpha: 1).setStroke()
        marks.stroke()
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 1 ? "" : "@2x"
        let target = directory.appendingPathComponent("icon_\(size)x\(size)\(suffix).png")
        try bitmap.representation(using: .png, properties: [:])!.write(to: target)
    }
}
