// SpaceCut 抽帧检测：单帧识别与画面形态分析。
// 用法一：frame_probe <图片1> [图片2 ...]
//   每张图输出一行 JSON，字段：frame, width, height, text_lines, barcodes, visual, error
// 用法二：frame_probe --selftest
//   只验证 Vision 框架可加载并执行，输出 {"ok":true,"vision":true}
//
// 说明：文本识别用 Vision（zh-Hans + en-US，accurate，关闭语言纠正）。
// 条码检测用 VNDetectBarcodesRequest。
// 画面形态分析为自写算法：把图片缩小到小位图后按像素统计，不依赖第三方库。

import Foundation
import Vision
import CoreGraphics
import ImageIO

struct TextLine: Codable {
    let text: String
    let conf: Float
    let box: [Double]   // 归一化 [x, y, w, h]，y 自画面顶部向下
}

struct BarcodeItem: Codable {
    let sym: String
    let payload: String
    let conf: Float
    let box: [Double]   // 归一化 [x, y, w, h]，y 自画面顶部向下
}

struct BandInfo: Codable {
    let edge: String        // "top" 或 "bottom"
    let y0: Double
    let y1: Double
    let color: [Int]        // 条带平均 RGB，0 到 255
    let uniformity: Double  // 条带内主色占比，0 到 1
}

struct DesktopInfo: Codable {
    let menubar: Double
    let dock: Double
    let border: Double
    let wallpaper: Double
    let untrimmed_score: Double
    let is_untrimmed: Bool
}

struct VisualInfo: Codable {
    let width: Int          // 原图像素宽
    let height: Int         // 原图像素高
    let mean_luma: Double   // 平均亮度，0 到 1
    let dominant_ratio: Double // 面积最大的量化颜色占比，0 到 1
    let black_ratio: Double // 近黑像素占比，0 到 1
    let is_black: Bool
    let is_solid: Bool
    let desktop: DesktopInfo
    let bands: [BandInfo]
}

struct FrameResult: Codable {
    let frame: String
    let width: Int
    let height: Int
    let text_lines: [TextLine]
    let barcodes: [BarcodeItem]
    let visual: VisualInfo?
    let error: String?
}

// MARK: - 位图

struct Bitmap {
    let w: Int
    let h: Int
    var px: [UInt8] // RGBA，每像素 4 字节，行 0 为画面顶部
}

func makeBitmap(_ cg: CGImage, maxW: Int, maxH: Int) -> Bitmap? {
    let sw = cg.width
    let sh = cg.height
    guard sw > 0, sh > 0 else { return nil }
    var tw = maxW
    var th = Int((Double(sh) * Double(maxW) / Double(sw)).rounded())
    if th < 1 { th = 1 }
    if th > maxH {
        th = maxH
        tw = Int((Double(sw) * Double(maxH) / Double(sh)).rounded())
        if tw < 1 { tw = 1 }
    }
    let bytesPerRow = tw * 4
    var buf = [UInt8](repeating: 0, count: bytesPerRow * th)
    let cs = CGColorSpaceCreateDeviceRGB()
    let info = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
    let ok: Bool = buf.withUnsafeMutableBytes { ptr -> Bool in
        guard let base = ptr.baseAddress else { return false }
        guard let ctx = CGContext(data: base, width: tw, height: th,
                                  bitsPerComponent: 8, bytesPerRow: bytesPerRow,
                                  space: cs, bitmapInfo: info) else { return false }
        ctx.interpolationQuality = .medium
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: tw, height: th))
        return true
    }
    if !ok { return nil }
    // CGBitmapContext 的缓冲行 0 对应画面顶部（已用带上下色块的测试图核对）。
    return Bitmap(w: tw, h: th, px: buf)
}

@inline(__always) func clamp01(_ v: Double) -> Double {
    return v < 0 ? 0 : (v > 1 ? 1 : v)
}

// MARK: - 画面形态分析

struct RowStats {
    let mean: [Double]
    let uniform: Double
    let bin: Int
}

func binCenter(_ bin: Int) -> [Double] {
    let r = Double((bin >> 8) & 0xF) * 16.0 + 8.0
    let g = Double((bin >> 4) & 0xF) * 16.0 + 8.0
    let b = Double(bin & 0xF) * 16.0 + 8.0
    return [r, g, b]
}

func rowStats(_ bm: Bitmap, _ y: Int) -> RowStats {
    let w = bm.w
    var sr = 0.0, sg = 0.0, sb = 0.0
    var bins = [Int](repeating: 0, count: 4096)
    for x in 0..<w {
        let i = (y * w + x) * 4
        let r = Int(bm.px[i]), g = Int(bm.px[i + 1]), b = Int(bm.px[i + 2])
        sr += Double(r); sg += Double(g); sb += Double(b)
        bins[((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)] += 1
    }
    let n = Double(max(1, w))
    let mr = sr / n, mg = sg / n, mb = sb / n
    var maxBin = 0
    var maxBinIdx = 0
    for (idx, c) in bins.enumerated() {
        if c > maxBin { maxBin = c; maxBinIdx = idx }
    }
    // 行均匀度用主色量化格占比，文字行不会把条带判据打断
    return RowStats(mean: [mr, mg, mb], uniform: Double(maxBin) / n, bin: maxBinIdx)
}

func regionUniformity(_ bm: Bitmap, yStart: Int, yEnd: Int) -> (Double, [Double]) {
    var bins = [Int](repeating: 0, count: 4096)
    var total = 0
    var sr = 0.0, sg = 0.0, sb = 0.0
    for y in yStart..<yEnd {
        for x in 0..<bm.w {
            let i = (y * bm.w + x) * 4
            let r = Int(bm.px[i]), g = Int(bm.px[i + 1]), b = Int(bm.px[i + 2])
            bins[((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)] += 1
            sr += Double(r); sg += Double(g); sb += Double(b)
            total += 1
        }
    }
    var maxBin = 0
    for c in bins { if c > maxBin { maxBin = c } }
    let n = Double(max(1, total))
    return (Double(maxBin) / n, [sr / n, sg / n, sb / n])
}

struct StripStats {
    let uniform: Double
    let edge: Double
    let bins1pct: Int
}

func stripStats(_ bm: Bitmap, yStart: Int, yEnd: Int, xStart: Int, xEnd: Int) -> StripStats {
    let xs = max(0, min(bm.w, xStart))
    let xe = max(xs, min(bm.w, xEnd))
    let ys = max(0, min(bm.h, yStart))
    let ye = max(ys, min(bm.h, yEnd))
    var bins = [Int](repeating: 0, count: 4096)
    var total = 0
    var edges = 0
    var pairs = 0
    for y in ys..<ye {
        for x in xs..<xe {
            let i = (y * bm.w + x) * 4
            let r = Int(bm.px[i]), g = Int(bm.px[i + 1]), b = Int(bm.px[i + 2])
            bins[((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)] += 1
            total += 1
            if x + 1 < xe {
                let j = (y * bm.w + x + 1) * 4
                let l1 = 0.299 * Double(r) + 0.587 * Double(g) + 0.114 * Double(b)
                let l2 = 0.299 * Double(bm.px[j]) + 0.587 * Double(bm.px[j + 1]) + 0.114 * Double(bm.px[j + 2])
                if abs(l1 - l2) >= 28 { edges += 1 }
                pairs += 1
            }
        }
    }
    var maxBin = 0
    var bins1pct = 0
    let threshold = Double(total) * 0.01
    for c in bins {
        if c > maxBin { maxBin = c }
        if Double(c) >= threshold && c > 0 { bins1pct += 1 }
    }
    let uniform = total > 0 ? Double(maxBin) / Double(total) : 0
    let edge = pairs > 0 ? Double(edges) / Double(pairs) : 0
    return StripStats(uniform: uniform, edge: edge, bins1pct: bins1pct)
}

func analyzeBitmap(_ bm: Bitmap, originalW: Int, originalH: Int) -> VisualInfo {
    let w = bm.w
    let h = bm.h
    let n = max(1, w * h)

    var lum = [Double](repeating: 0, count: w * h)
    var bins = [Int](repeating: 0, count: 4096)
    var sumL = 0.0
    var blackCount = 0
    for y in 0..<h {
        for x in 0..<w {
            let i = (y * w + x) * 4
            let r = Int(bm.px[i]), g = Int(bm.px[i + 1]), b = Int(bm.px[i + 2])
            let l = 0.299 * Double(r) + 0.587 * Double(g) + 0.114 * Double(b)
            lum[y * w + x] = l
            sumL += l
            if l < 12 { blackCount += 1 }
            bins[((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)] += 1
        }
    }
    let meanLuma = sumL / Double(n) / 255.0
    let blackRatio = Double(blackCount) / Double(n)
    var maxBin = 0
    for c in bins { if c > maxBin { maxBin = c } }
    let dominantRatio = Double(maxBin) / Double(n)

    // 顶部菜单栏条带：前 4% 高度，且下方 1.2% 到 10% 高度内要有贯穿整行的颜色分界
    let mbRows = max(2, Int((0.04 * Double(h)).rounded()))
    let mb = stripStats(bm, yStart: 0, yEnd: min(h, mbRows), xStart: 0, xEnd: w)
    let mbUniform = clamp01((mb.uniform - 0.45) / 0.35)
    let mbEdge = clamp01(mb.edge / 0.05)
    var boundary = 0.0
    let scanY0 = max(1, Int(0.012 * Double(h)))
    let scanY1 = min(h - 1, Int(0.10 * Double(h)))
    if scanY1 > scanY0 {
        // 菜单栏高度通常在画面高度的 1.5% 到 5.5%，过高的整行色块(如网页顶栏)不算菜单栏
        let menuLimit = Int(0.055 * Double(h))
        for y in scanY0..<scanY1 {
            var cnt = 0
            for x in 0..<w {
                if abs(lum[y * w + x] - lum[(y - 1) * w + x]) >= 10 { cnt += 1 }
            }
            let frac = Double(cnt) / Double(w)
            if frac > boundary && y <= menuLimit { boundary = frac }
        }
    }
    let boundaryStrength = clamp01((boundary - 0.35) / 0.5)
    var menubarScore = 0.30 * mbUniform + 0.30 * mbEdge + 0.40 * boundaryStrength
    if mb.edge < 0.008 || mb.uniform < 0.35 { menubarScore = 0.0 }
    if boundaryStrength <= 0.0 { menubarScore *= 0.5 }
    menubarScore = clamp01(menubarScore)

    // 底部 Dock 条带：后 8.5% 高度，只看中间 70% 宽度
    let dockRows = max(2, Int((0.085 * Double(h)).rounded()))
    let dock = stripStats(bm, yStart: max(0, h - dockRows), yEnd: h,
                          xStart: Int(0.15 * Double(w)), xEnd: Int(0.85 * Double(w)))
    var dockScore = 0.0
    if dock.edge >= 0.06 {
        dockScore = 0.45 * clamp01(dock.edge / 0.16)
            + 0.35 * clamp01(Double(dock.bins1pct) / 5.0)
            + 0.20 * clamp01((dock.uniform - 0.25) / 0.35)
        dockScore = clamp01(dockScore)
    }

    // 窗口边框：贯穿画面高度 45% 以上的强对比竖线，加贯穿宽度 45% 以上的横线。
    // 没有竖线时不算窗口边框，避免把卡片、表格横线当成窗口边框。
    var vLines = 0
    var lastV = -10
    if w >= 4 && h >= 4 {
        for x in 1..<(w - 1) {
            var cnt = 0
            for y in 0..<h {
                if abs(lum[y * w + x] - lum[y * w + x + 1]) >= 40 { cnt += 1 }
            }
            if Double(cnt) / Double(h) >= 0.45 {
                if x - lastV > 2 { vLines += 1 }
                lastV = x
            }
        }
    }
    var hLines = 0
    var lastH = -10
    if w >= 4 && h >= 4 {
        for y in 1..<(h - 1) {
            var cnt = 0
            for x in 0..<w {
                if abs(lum[y * w + x] - lum[(y + 1) * w + x]) >= 40 { cnt += 1 }
            }
            if Double(cnt) / Double(w) >= 0.45 {
                if y - lastH > 2 { hLines += 1 }
                lastH = y
            }
        }
    }
    let borderScore = vLines > 0 ? clamp01(Double(vLines + hLines) / 3.0) : 0.0

    // 桌面壁纸：外圈 4% 边框的主色占比，只作为其他信号的辅助加分
    let t = max(1, Int(0.04 * Double(min(w, h))))
    var ringBins = [Int](repeating: 0, count: 4096)
    var ringTotal = 0
    for y in 0..<h {
        for x in 0..<w {
            if x < t || x >= w - t || y < t || y >= h - t {
                let i = (y * w + x) * 4
                let r = Int(bm.px[i]), g = Int(bm.px[i + 1]), b = Int(bm.px[i + 2])
                ringBins[((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)] += 1
                ringTotal += 1
            }
        }
    }
    var ringMax = 0
    for c in ringBins { if c > ringMax { ringMax = c } }
    let ringDom = ringTotal > 0 ? Double(ringMax) / Double(ringTotal) : 0
    let wallpaperScore = clamp01((ringDom - 0.55) / 0.35)

    let core = max(menubarScore * 0.95, max(dockScore * 0.85, borderScore * 0.55))
    let we = min(1.0, core + 0.10 * wallpaperScore * min(1.0, core * 2.0))
    let isUntrimmed = we >= 0.55

    // 常驻条带候选：从顶部和底部分别向内扫描，直到行均匀度或颜色突变
    var bands: [BandInfo] = []
    let minBandRows = max(2, Int(ceil(0.02 * Double(h))))
    let maxBandRows = max(minBandRows, Int(0.28 * Double(h)))

    if h > 0 {
        let first = rowStats(bm, 0)
        if first.uniform >= 0.5 {
            let ref = binCenter(first.bin)
            var end = 1
            var y = 1
            while y < min(h, maxBandRows) {
                let rs = rowStats(bm, y)
                if rs.uniform < 0.5 { break }
                let rc = binCenter(rs.bin)
                let d = max(abs(rc[0] - ref[0]), max(abs(rc[1] - ref[1]), abs(rc[2] - ref[2])))
                if d > 28 { break }
                end = y + 1
                y += 1
            }
            if end >= minBandRows {
                let (uni, mean) = regionUniformity(bm, yStart: 0, yEnd: end)
                if uni >= 0.6 {
                    bands.append(BandInfo(edge: "top", y0: 0.0,
                                          y1: Double(end) / Double(h),
                                          color: [Int(mean[0].rounded()), Int(mean[1].rounded()), Int(mean[2].rounded())],
                                          uniformity: uni))
                }
            }
        }
    }

    if h > 0 {
        let last = rowStats(bm, h - 1)
        if last.uniform >= 0.5 {
            let ref = binCenter(last.bin)
            var start = h - 1
            var y = h - 2
            let minY = max(0, h - maxBandRows)
            while y >= minY {
                let rs = rowStats(bm, y)
                if rs.uniform < 0.5 { break }
                let rc = binCenter(rs.bin)
                let d = max(abs(rc[0] - ref[0]), max(abs(rc[1] - ref[1]), abs(rc[2] - ref[2])))
                if d > 28 { break }
                start = y
                y -= 1
            }
            let bandRows = h - start
            if bandRows >= minBandRows {
                let (uni, mean) = regionUniformity(bm, yStart: start, yEnd: h)
                if uni >= 0.6 {
                    bands.append(BandInfo(edge: "bottom", y0: Double(start) / Double(h),
                                          y1: 1.0,
                                          color: [Int(mean[0].rounded()), Int(mean[1].rounded()), Int(mean[2].rounded())],
                                          uniformity: uni))
                }
            }
        }
    }

    let isBlack = meanLuma < 0.045 || blackRatio >= 0.92
    let isSolid = dominantRatio >= 0.97

    let desktop = DesktopInfo(menubar: menubarScore, dock: dockScore, border: borderScore,
                              wallpaper: wallpaperScore,
                              untrimmed_score: clamp01(we), is_untrimmed: isUntrimmed)

    return VisualInfo(width: originalW, height: originalH,
                      mean_luma: meanLuma, dominant_ratio: dominantRatio,
                      black_ratio: blackRatio, is_black: isBlack, is_solid: isSolid,
                      desktop: desktop, bands: bands)
}

// MARK: - 识别

func clampBox(_ rect: CGRect) -> [Double] {
    var x = Double(rect.minX)
    var y = Double(1.0 - rect.maxY)
    var w = Double(rect.width)
    var h = Double(rect.height)
    if x < 0 { w += x; x = 0 }
    if y < 0 { h += y; y = 0 }
    if x + w > 1 { w = max(0, 1 - x) }
    if y + h > 1 { h = max(0, 1 - y) }
    return [x, y, w, h]
}

func processImage(path: String) -> FrameResult {
    let name = URL(fileURLWithPath: path).lastPathComponent
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        return FrameResult(frame: name, width: 0, height: 0, text_lines: [], barcodes: [],
                           visual: nil, error: "无法读取图片")
    }
    let w = cg.width
    let h = cg.height

    let textReq = VNRecognizeTextRequest()
    textReq.recognitionLevel = .accurate
    textReq.recognitionLanguages = ["zh-Hans", "en-US"]
    textReq.usesLanguageCorrection = false

    let codeReq = VNDetectBarcodesRequest()
    codeReq.symbologies = [.qr, .aztec, .pdf417, .code128, .code39, .ean13, .ean8,
                           .dataMatrix, .itf14, .i2of5]

    var lines: [TextLine] = []
    var codes: [BarcodeItem] = []
    var errMsg: String? = nil

    do {
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([textReq, codeReq])
        for obs in (textReq.results ?? []) {
            guard let top = obs.topCandidates(1).first else { continue }
            lines.append(TextLine(text: top.string, conf: top.confidence, box: clampBox(obs.boundingBox)))
        }
        for obs in (codeReq.results ?? []) {
            let rawSym = obs.symbology.rawValue
            let sym = rawSym.hasPrefix("VNBarcodeSymbology") ? String(rawSym.dropFirst("VNBarcodeSymbology".count)) : rawSym
            codes.append(BarcodeItem(sym: sym,
                                     payload: obs.payloadStringValue ?? "",
                                     conf: obs.confidence,
                                     box: clampBox(obs.boundingBox)))
        }
    } catch {
        errMsg = "识别失败: \(error)"
    }

    var visual: VisualInfo? = nil
    if let bm = makeBitmap(cg, maxW: 180, maxH: 320) {
        visual = analyzeBitmap(bm, originalW: w, originalH: h)
    }

    return FrameResult(frame: name, width: w, height: h,
                       text_lines: lines, barcodes: codes, visual: visual, error: errMsg)
}

func runSelftest() -> Int32 {
    let cs = CGColorSpaceCreateDeviceRGB()
    let info = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
    guard let ctx = CGContext(data: nil, width: 64, height: 64, bitsPerComponent: 8,
                              bytesPerRow: 64 * 4, space: cs, bitmapInfo: info) else {
        print("{\"ok\":false,\"error\":\"context\"}")
        return 1
    }
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: 64, height: 64))
    guard let cg = ctx.makeImage() else {
        print("{\"ok\":false,\"error\":\"image\"}")
        return 1
    }
    let t = VNRecognizeTextRequest()
    t.recognitionLevel = .accurate
    let b = VNDetectBarcodesRequest()
    do {
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([t, b])
        print("{\"ok\":true,\"vision\":true}")
        return 0
    } catch {
        print("{\"ok\":false,\"error\":\"vision\"}")
        return 1
    }
}

// MARK: - 入口

let args = Array(CommandLine.arguments.dropFirst())
if args.count == 1 && args[0] == "--selftest" {
    exit(runSelftest())
}
if args.isEmpty {
    FileHandle.standardError.write("usage: frame_probe <image>...\n".data(using: .utf8)!)
    exit(2)
}

var results = [FrameResult](repeating: FrameResult(frame: "", width: 0, height: 0,
                                                    text_lines: [], barcodes: [],
                                                    visual: nil, error: "未处理"),
                             count: args.count)
let lock = NSLock()
let started = Date()

DispatchQueue.concurrentPerform(iterations: args.count) { i in
    autoreleasepool {
        let r = processImage(path: args[i])
        lock.lock()
        results[i] = r
        lock.unlock()
    }
}

let encoder = JSONEncoder()
encoder.outputFormatting = [.sortedKeys]
for r in results {
    if let data = try? encoder.encode(r), let s = String(data: data, encoding: .utf8) {
        print(s)
    } else {
        print("{\"frame\":\"\(URL(fileURLWithPath: r.frame).lastPathComponent)\",\"error\":\"编码失败\"}")
    }
}
let elapsed = Date().timeIntervalSince(started)
FileHandle.standardError.write("frames=\(args.count) elapsed=\(String(format: "%.2f", elapsed))s\n".data(using: .utf8)!)
