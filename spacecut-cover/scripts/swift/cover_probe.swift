// SpaceCut 封面可读性探针。
// 用法：cover_probe <图片1> [图片2 ...]
// 每张图输出一行 JSON：
//   { file, width, height, lines: [{text, conf, box}], thumbnail: {width, height, lines}, error }
// 用 Vision 做整图识别（accurate、zh-Hans + en-US、关闭语言纠正），再把图缩到 200 像素宽识别一次。
// 另外支持 cover_probe --selftest，检查 Vision 与缩略图缩放是否可用。

import Foundation
import Vision
import CoreGraphics
import ImageIO

struct TextLine: Codable {
    let text: String
    let conf: Double
    let box: [Double]   // 归一化 [x, y, w, h]，y 从画面顶部向下
}

struct ThumbResult: Codable {
    let width: Int
    let height: Int
    let lines: [TextLine]
}

struct ProbeResult: Codable {
    let file: String
    let width: Int
    let height: Int
    let lines: [TextLine]
    let thumbnail: ThumbResult?
    let error: String?
}

func clampBox(_ rect: CGRect) -> [Double] {
    var x = Double(rect.minX)
    var y = Double(1.0 - rect.maxY)
    var w = Double(rect.width)
    var h = Double(rect.height)
    if x < 0 { w += x; x = 0 }
    if y < 0 { h += y; y = 0 }
    if x + w > 1 { w = max(0, 1 - x) }
    if y + h > 1 { h = max(0, 1 - y) }
    return [
        (x * 10000).rounded() / 10000,
        (y * 10000).rounded() / 10000,
        (w * 10000).rounded() / 10000,
        (h * 10000).rounded() / 10000,
    ]
}

func recognize(_ cg: CGImage) throws -> [TextLine] {
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.usesLanguageCorrection = false
    let handler = VNImageRequestHandler(cgImage: cg, options: [:])
    try handler.perform([req])
    var lines: [TextLine] = []
    for obs in (req.results ?? []) {
        guard let top = obs.topCandidates(1).first else { continue }
        let text = top.string
        if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { continue }
        lines.append(TextLine(text: text,
                              conf: (Double(top.confidence) * 1000).rounded() / 1000,
                              box: clampBox(obs.boundingBox)))
    }
    lines.sort { a, b in
        let dy = a.box[1] - b.box[1]
        if abs(dy) > 0.015 { return dy < 0 }
        return a.box[0] < b.box[0]
    }
    return lines
}

func downscale(_ cg: CGImage, targetWidth: Int) -> CGImage? {
    let sw = cg.width
    let sh = cg.height
    guard sw > 0, sh > 0, targetWidth > 0 else { return nil }
    let th = max(1, Int((Double(sh) * Double(targetWidth) / Double(sw)).rounded()))
    let bytesPerRow = targetWidth * 4
    let cs = CGColorSpaceCreateDeviceRGB()
    let info = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
    guard let ctx = CGContext(data: nil, width: targetWidth, height: th,
                              bitsPerComponent: 8, bytesPerRow: bytesPerRow,
                              space: cs, bitmapInfo: info) else { return nil }
    ctx.interpolationQuality = .high
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: targetWidth, height: th))
    ctx.draw(cg, in: CGRect(x: 0, y: 0, width: targetWidth, height: th))
    return ctx.makeImage()
}

func process(_ path: String) -> ProbeResult {
    let name = URL(fileURLWithPath: path).lastPathComponent
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        return ProbeResult(file: name, width: 0, height: 0, lines: [],
                           thumbnail: nil, error: "无法读取图片")
    }
    let w = cg.width
    let h = cg.height
    var errMsg: String? = nil
    var lines: [TextLine] = []
    var thumb: ThumbResult? = nil
    do {
        lines = try recognize(cg)
    } catch {
        errMsg = "整图识别失败: \(error)"
    }
    if let small = downscale(cg, targetWidth: 200) {
        do {
            let slines = try recognize(small)
            thumb = ThumbResult(width: small.width, height: small.height, lines: slines)
        } catch {
            if errMsg == nil { errMsg = "缩略图识别失败: \(error)" }
        }
    } else if errMsg == nil {
        errMsg = "缩略图缩放失败"
    }
    return ProbeResult(file: name, width: w, height: h, lines: lines, thumbnail: thumb, error: errMsg)
}

func runSelftest() -> Int32 {
    let cs = CGColorSpaceCreateDeviceRGB()
    let info = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
    guard let ctx = CGContext(data: nil, width: 200, height: 120, bitsPerComponent: 8,
                              bytesPerRow: 200 * 4, space: cs, bitmapInfo: info) else {
        print("{\"ok\":false,\"error\":\"context\"}")
        return 1
    }
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: 200, height: 120))
    guard let cg = ctx.makeImage() else {
        print("{\"ok\":false,\"error\":\"image\"}")
        return 1
    }
    do {
        _ = try recognize(cg)
        guard let small = downscale(cg, targetWidth: 200), small.width == 200 else {
            print("{\"ok\":false,\"vision\":true,\"thumbnail\":false}")
            return 1
        }
        _ = try recognize(small)
        print("{\"ok\":true,\"vision\":true,\"thumbnail\":true}")
        return 0
    } catch {
        print("{\"ok\":false,\"error\":\"vision\"}")
        return 1
    }
}

let args = Array(CommandLine.arguments.dropFirst())
if args.count == 1 && args[0] == "--selftest" {
    exit(runSelftest())
}
if args.isEmpty {
    FileHandle.standardError.write("usage: cover_probe <image>...\n".data(using: .utf8)!)
    exit(2)
}

let encoder = JSONEncoder()
encoder.outputFormatting = [.sortedKeys]
for path in args {
    let r = process(path)
    if let data = try? encoder.encode(r), let s = String(data: data, encoding: .utf8) {
        print(s)
    } else {
        print("{\"file\":\"\(URL(fileURLWithPath: path).lastPathComponent)\",\"error\":\"编码失败\"}")
    }
}
