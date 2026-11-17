// アプリアイコン(1024px PNG)を描く: 重なったスライド(Layer)と、分岐・合流する線(Branch)。
import AppKit

let size: CGFloat = 1024
let img = NSImage(size: NSSize(width: size, height: size))
img.lockFocus()
let ctx = NSGraphicsContext.current!.cgContext

// 背景(角丸の正方形)
let bg = NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185)
NSGradient(colors: [NSColor(red: 0.15, green: 0.39, blue: 0.92, alpha: 1), NSColor(red: 0.49, green: 0.23, blue: 0.93, alpha: 1)])!
    .draw(in: bg, angle: -60)

// 重なったスライド
let cards: [(CGFloat, CGFloat, NSColor)] = [
    (330, 520, NSColor(white: 1, alpha: 0.35)),
    (290, 480, NSColor(white: 1, alpha: 0.6)),
    (250, 440, NSColor.white),
]
for (x, y, c) in cards {
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 24, color: NSColor(white: 0, alpha: 0.18).cgColor)
    c.setFill()
    NSBezierPath(roundedRect: NSRect(x: x, y: y, width: 420, height: 270), xRadius: 34, yRadius: 34).fill()
    ctx.restoreGState()
}
// 一番上のスライドの「タイトル」
NSColor(red: 0.15, green: 0.39, blue: 0.92, alpha: 1).setFill()
NSBezierPath(roundedRect: NSRect(x: 290, y: 630, width: 220, height: 34), xRadius: 17, yRadius: 17).fill()
NSColor(white: 0.85, alpha: 1).setFill()
for (i, w) in [300, 250].enumerated() {
    NSBezierPath(roundedRect: NSRect(x: 290, y: 570 - CGFloat(i) * 50, width: CGFloat(w), height: 22), xRadius: 11, yRadius: 11).fill()
}

// 分岐して合流する経路
let path = NSBezierPath()
path.lineWidth = 34
path.lineCapStyle = .round
path.move(to: NSPoint(x: 230, y: 300))
path.line(to: NSPoint(x: 380, y: 300))
path.curve(to: NSPoint(x: 640, y: 300), controlPoint1: NSPoint(x: 460, y: 300), controlPoint2: NSPoint(x: 560, y: 300))
path.line(to: NSPoint(x: 794, y: 300))
let detour = NSBezierPath()
detour.lineWidth = 34
detour.lineCapStyle = .round
detour.move(to: NSPoint(x: 380, y: 300))
detour.curve(to: NSPoint(x: 640, y: 300), controlPoint1: NSPoint(x: 450, y: 170), controlPoint2: NSPoint(x: 570, y: 170))
NSColor.white.setStroke()
path.stroke()
NSColor(red: 0.98, green: 0.71, blue: 0.83, alpha: 1).setStroke()
detour.stroke()
for x in [230.0, 380.0, 640.0, 794.0] {
    NSColor.white.setFill()
    NSBezierPath(ovalIn: NSRect(x: x - 34, y: 266, width: 68, height: 68)).fill()
}
img.unlockFocus()

let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
