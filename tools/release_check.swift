// Does with a finished release what an app that is told of it does: the same code reads update.json and accepts the zip.
// tools/release.py puts it into a small app that has the same keys and an older version.
import Foundation

@main
@MainActor
enum Check {
    static func main() {
        let from = URL(fileURLWithPath: CommandLine.arguments[1]), u = Updater()
        do {
            try FileManager.default.createDirectory(at: u.folder, withIntermediateDirectories: true)
            let data = try Data(contentsOf: from.appendingPathComponent("update.json")), r = try Release.read(data)
            try data.write(to: u.named)
            try FileManager.default.copyItem(at: from.appendingPathComponent(r.file), to: u.folder.appendingPathComponent(r.file))
            try u.accept(r)
            print("accepted \(r.version) \(r.build) \(r.sha256)")
        } catch {
            print("refused: \((error as? Refusal)?.why ?? error.localizedDescription)")
            exit(1)
        }
    }
}
