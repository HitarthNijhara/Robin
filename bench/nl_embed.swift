// Apple's built-in on-device sentence embeddings (NaturalLanguage framework), for bench/embeddings.py.
// Reads a JSON array of strings on stdin, prints a JSON array of vectors. No network, no download.
// Build: swiftc -O bench/nl_embed.swift -o <scratch>/nl_embed
import Foundation
import NaturalLanguage

let data = FileHandle.standardInput.readDataToEndOfFile()
guard let texts = try? JSONSerialization.jsonObject(with: data) as? [String],
      let model = NLEmbedding.sentenceEmbedding(for: .english) else {
    FileHandle.standardError.write("no input or no English sentence embedding on this Mac\n".data(using: .utf8)!)
    exit(1)
}
let vectors: [[Double]] = texts.map { model.vector(for: $0) ?? Array(repeating: 0, count: model.dimension) }
let out = try JSONSerialization.data(withJSONObject: vectors)
FileHandle.standardOutput.write(out)
