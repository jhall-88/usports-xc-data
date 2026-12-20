// OCR a scanned PDF with macOS Vision and print one JSON object per text line:
// {"page":1,"text":"...","x":0.12,"y":0.34,"w":0.2,"h":0.01,"conf":0.98}
// x/y are from the top-left in page fractions, so rows can be rebuilt by y and columns by x.
// Usage: swift pdf_ocr.swift <file.pdf> [scale=3]
import Foundation
import PDFKit
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count >= 2, let doc = PDFDocument(url: URL(fileURLWithPath: args[1])) else {
    FileHandle.standardError.write("usage: pdf_ocr.swift <file.pdf> [scale]\n".data(using: .utf8)!)
    exit(1)
}
let scale = args.count >= 3 ? CGFloat(Double(args[2]) ?? 3) : 3

for i in 0..<doc.pageCount {
    guard let page = doc.page(at: i) else { continue }
    let box = page.bounds(for: .mediaBox)
    let size = NSSize(width: box.width * scale, height: box.height * scale)
    let img = page.thumbnail(of: size, for: .mediaBox)
    guard let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { continue }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = false
    req.recognitionLanguages = ["en-US", "fr-FR"]
    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
    for obs in (req.results ?? []) {
        guard let top = obs.topCandidates(1).first else { continue }
        let b = obs.boundingBox
        let rec: [String: Any] = [
            "page": i + 1, "text": top.string,
            "x": Double(b.minX), "y": Double(1 - b.maxY), "w": Double(b.width), "h": Double(b.height),
            "conf": Double(top.confidence),
        ]
        if let d = try? JSONSerialization.data(withJSONObject: rec), let s = String(data: d, encoding: .utf8) {
            print(s)
        }
    }
}
