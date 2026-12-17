// Robin's OCR helper: text in images with Apple Vision (VNRecognizeTextRequest), ON-DEVICE, English + Hindi.
//
// - Apple frameworks only (Foundation, Vision, ImageIO). No network, no third-party code.
// - READ-ONLY: opens each image file for reading; never writes, moves, renames or deletes anything.
// - Output: one JSON line per file: {"file": str, "text": str, "lines": int} or {"file": str, "error": str}.
//   `--languages` prints the recognition languages this Mac supports.
//
// Build:  swiftc -O -swift-version 5 vision/RobinOCR.swift -o vision/build/robin-ocr
// Run:    vision/build/robin-ocr /path/to/image.jpg [more images…]

import Foundation
import ImageIO
import Vision

func line(_ obj: [String: Any]) {
    let d = (try? JSONSerialization.data(withJSONObject: obj)) ?? Data("{}".utf8)
    FileHandle.standardOutput.write(d)
    FileHandle.standardOutput.write(Data([0x0A]))
}

// Vision reads one script per pass: English (Latin) first, then Hindi (Devanagari); lines are merged.
func request(_ language: String) -> VNRecognizeTextRequest {
    let r = VNRecognizeTextRequest()
    r.recognitionLevel = .accurate
    r.usesLanguageCorrection = true
    r.recognitionLanguages = [language]
    return r
}

func passes() -> [String] {
    let supported = (try? VNRecognizeTextRequest().supportedRecognitionLanguages()) ?? []
    return ["en-US", "hi-IN"].filter { supported.contains($0) }
}

let devanagari = try! NSRegularExpression(pattern: "[\\u0900-\\u097F]")
func hasDevanagari(_ s: String) -> Bool {
    devanagari.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) != nil
}

let args = Array(CommandLine.arguments.dropFirst())
if args.first == "--languages" {
    line(["languages": (try? VNRecognizeTextRequest().supportedRecognitionLanguages()) ?? [], "passes": passes()])
    exit(0)
}
for path in args {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(src, 0, nil) else {
        line(["file": path, "error": "not an image"])
        continue
    }
    do {
        var texts: [String] = []
        for lang in passes() {
            let req = request(lang)
            try VNImageRequestHandler(cgImage: image, options: [:]).perform([req])
            for t in (req.results ?? []).compactMap({ $0.topCandidates(1).first?.string }) {
                // the Hindi pass adds only Devanagari lines (the English pass already read the Latin ones)
                if (lang == "en-US" || hasDevanagari(t)) && !texts.contains(t) { texts.append(t) }
            }
        }
        line(["file": path, "text": texts.joined(separator: "\n"), "lines": texts.count])
    } catch {
        line(["file": path, "error": String(describing: error)])
    }
}
