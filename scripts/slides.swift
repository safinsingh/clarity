// Offline slide OCR. No images are uploaded and we don't identify faces.
import Foundation
import Vision
import ImageIO

func recognize(_ path: String) throws -> [String] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    request.usesLanguageCorrection = false
    try VNImageRequestHandler(url: URL(fileURLWithPath: path), options: [:]).perform([request])
    return (request.results ?? []).compactMap { line in
        guard let best = line.topCandidates(1).first, best.confidence >= 0.45 else { return nil }
        // Ignore the small webcam tile at the far right.
        guard line.boundingBox.minX < 0.915 else { return nil }
        return best.string
    }
}
for path in CommandLine.arguments.dropFirst() {
    autoreleasepool {
        let strings: [String]
        do {strings = try recognize(path)} catch {fputs("OCR error: \(error)\n", stderr); return}
        if let data = try? JSONEncoder().encode(strings) {
            print(String(decoding: data, as: UTF8.self))
        }
    }
}
