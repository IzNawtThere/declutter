import Foundation

struct TrashResult: Encodable {
    let ok: Bool
    let trashed_path: String?
    let error: String?
}

func emit(_ result: TrashResult) -> Never {
    let encoder = JSONEncoder()
    if let data = try? encoder.encode(result), let text = String(data: data, encoding: .utf8) {
        print(text)
    }
    exit(result.ok ? 0 : 1)
}

guard CommandLine.arguments.count >= 2 else {
    emit(TrashResult(ok: false, trashed_path: nil, error: "Usage: declutter-trash <path>"))
}

let inputPath = CommandLine.arguments[1]
let srcURL = URL(fileURLWithPath: inputPath)

guard FileManager.default.fileExists(atPath: srcURL.path) else {
    emit(TrashResult(ok: false, trashed_path: nil, error: "File does not exist: \(inputPath)"))
}

var resultingURL: NSURL?
do {
    try FileManager.default.trashItem(at: srcURL, resultingItemURL: &resultingURL)
    emit(TrashResult(ok: true, trashed_path: resultingURL?.path, error: nil))
} catch {
    emit(TrashResult(ok: false, trashed_path: nil, error: error.localizedDescription))
}
