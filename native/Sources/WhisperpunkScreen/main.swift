import AppKit
import Foundation
import Vision

// Separate executable so screenshot/OCR work never initializes in the audio helper.
func imageURL(_ image: CGImage, edge: Double, pixels: Double, type: NSBitmapImageRep.FileType) throws -> String {
    let scale = min(1, edge / Double(max(image.width, image.height)), sqrt(pixels / Double(image.width * image.height)))
    let width = max(1, Int(Double(image.width) * scale)), height = max(1, Int(Double(image.height) * scale))
    guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                  bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
        throw NSError(domain: "Selflayer", code: 4)
    }
    context.setFillColor(CGColor(gray: 1, alpha: 1)); context.fill(CGRect(x: 0, y: 0, width: width, height: height))
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
    guard let resized = context.makeImage(), let data = NSBitmapImageRep(cgImage: resized).representation(using: type, properties: [.compressionFactor: 0.9]) else {
        throw NSError(domain: "Selflayer", code: 5)
    }
    return "data:image/\(type == .jpeg ? "jpeg" : "png");base64," + data.base64EncodedString()
}
func recognize(_ url: URL, ocr: Bool = false) throws -> [String: Any] {
    guard let image = NSImage(contentsOf: url),
          let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        throw NSError(domain: "Selflayer", code: 1, userInfo: [NSLocalizedDescriptionKey: "Could not read screenshot"])
    }
    var text = ""
    if ocr {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US", "ru-RU"]
        request.automaticallyDetectsLanguage = true
        request.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: cg).perform([request])
        text = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
    }
    return ["text": String(text.prefix(48_000)),
            "thumbnail": try imageURL(cg, edge: 400, pixels: 160_000, type: .png),
            "image": try imageURL(cg, edge: 1024, pixels: 786_432, type: .jpeg),
            "width": cg.width, "height": cg.height]
}

do {
    if ["--self-test", "--make-test-image"].contains(CommandLine.arguments.dropFirst().first ?? "") {
        let image = NSImage(size: NSSize(width: 800, height: 320))
        image.lockFocus()
        NSColor.white.setFill(); NSRect(x: 0, y: 0, width: 800, height: 320).fill()
        ("def add(a, b):\n    return a - b" as NSString).draw(at: NSPoint(x: 25, y: 140), withAttributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 30, weight: .regular), .foregroundColor: NSColor.black
        ])
        NSColor.red.setFill(); NSBezierPath(ovalIn: NSRect(x: 620, y: 210, width: 70, height: 70)).fill()
        NSColor.blue.setFill(); NSRect(x: 620, y: 50, width: 70, height: 70).fill()
        image.unlockFocus()
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("whisperpunk-ocr-test-\(UUID().uuidString).png")
        defer { try? FileManager.default.removeItem(at: url) }
        guard let tiff = image.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff),
              let png = bitmap.representation(using: .png, properties: [:]) else { fatalError("Test image failed") }
        try png.write(to: url)
        if CommandLine.arguments.dropFirst().first == "--make-test-image" {
            guard CommandLine.arguments.count == 3 else { throw NSError(domain: "Selflayer", code: 6) }
            try png.write(to: URL(fileURLWithPath: CommandLine.arguments[2]))
            print("{\"synthetic_image\":true}")
            exit(0)
        }
        let result = try recognize(url, ocr: true)
        guard let text = result["text"] as? String, text.contains("def add"), text.contains("return"),
              let thumbnail = result["thumbnail"] as? String, thumbnail.hasPrefix("data:image/png;base64,"),
              let fullImage = result["image"] as? String, fullImage.hasPrefix("data:image/jpeg;base64,") else {
            throw NSError(domain: "Selflayer", code: 2, userInfo: [NSLocalizedDescriptionKey: "OCR regression failed"])
        }
        print("{\"ocr\":true,\"thumbnail\":true,\"vision_image\":true,\"synthetic_input\":true}")
    } else {
        guard CommandLine.arguments.count == 2 else {
            throw NSError(domain: "Selflayer", code: 3, userInfo: [NSLocalizedDescriptionKey: "Expected screenshot file"])
        }
        let result = try recognize(URL(fileURLWithPath: CommandLine.arguments[1]))
        let data = try JSONSerialization.data(withJSONObject: result)
        print(String(decoding: data, as: UTF8.self))
    }
} catch {
    // No screenshot content, local file paths, or model prompts in diagnostics.
    FileHandle.standardError.write(Data("Screenshot preparation failed. Try a smaller region.\n".utf8))
    exit(1)
}
