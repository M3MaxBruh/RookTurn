// The button with which the maintainer makes one version. tools/release.py builds this app for one commit, and a person opens it.
// So the question for a finger only ever follows a click by that person. It runs "release.py make" and shows in plain words what comes of it.
import Cocoa

let what = (try? JSONSerialization.jsonObject(with: Data(contentsOf: Bundle.main.url(forResource: "what", withExtension: "json")!))) as? [String: String] ?? [:]
let number = what["version"] ?? "", folder = URL(fileURLWithPath: what["folder"] ?? "/"), files = FileManager.default

final class Desk: NSObject, NSApplicationDelegate {
    var window: NSWindow!
    let title = NSTextField(labelWithString: ""), text = NSTextField(wrappingLabelWithString: ""), facts = NSTextField(wrappingLabelWithString: ""), first = NSButton(), second = NSButton(), busy = NSProgressIndicator()
    var does: [() -> Void] = [{}, {}], working = false, heard = Data(), shown = ""

    func show(_ t: String, _ x: String, _ f: String = "", _ buttons: [(String, () -> Void)]) {
        (title.stringValue, text.stringValue, facts.stringValue, facts.isHidden) = (t, x, f, f.isEmpty)
        for (i, b) in [first, second].enumerated() {
            b.isHidden = i >= buttons.count
            if i < buttons.count { (b.title, does[i]) = (buttons[i].0, buttons[i].1) }
        }
        busy.isHidden = !working
        working ? busy.startAnimation(nil) : busy.stopAnimation(nil)
        window.setContentSize(window.contentView!.fittingSize)
        #if TESTING      // nobody sees this window, so it writes down what it says, and clicks its own first button once
        print("[\(t)] \(x) \(f) [\(buttons.map { $0.0 }.joined(separator: "|"))]")
        fflush(stdout)
        #endif
    }
    @objc func press(_ b: NSButton) { does[b === first ? 0 : 1]() }
    let quit = ("Quit", { NSApp.terminate(nil) } as () -> Void)

    func begin() {
        show("Make RookTurn \(number)", "This makes the version that people will download. Nothing goes on the internet.\n\nIt builds the app, which takes about half a minute. Then macOS asks for your finger or your Mac's password. That is your signature: only confirm it because you clicked here yourself.", "", [("Make it", make), quit])
    }
    func make() {
        guard !working else { return }
        (working, heard, shown) = (true, Data(), "")
        let p = Process(), pipe = Pipe()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        p.arguments = ["-B", what["tool"] ?? "", "make", what["commit"] ?? ""]
        p.environment = ProcessInfo.processInfo.environment.merging(["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "RELEASE_FOLDER": folder.path, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"]) { $1 }
        (p.standardInput, p.standardOutput, p.standardError) = (FileHandle.nullDevice, pipe, pipe)
        show("Building…", "This takes about half a minute.", "", [])
        do { try p.run() } catch { return end(1) }
        DispatchQueue.global().async {
            while case let d = pipe.fileHandleForReading.availableData, !d.isEmpty { DispatchQueue.main.async { self.hear(d) } }
            p.waitUntilExit()
            DispatchQueue.main.async { self.end(p.terminationStatus) }
        }
    }
    var said: String { String(decoding: heard, as: UTF8.self) }
    func hear(_ d: Data) {
        heard.append(d)
        guard shown.isEmpty, let r = said.range(of: "macOS asks for the signature now") else { return }
        shown = String(said[..<r.lowerBound]).components(separatedBy: "\n").filter { l in ["Version", "Build ", "SHA-256"].contains { l.hasPrefix($0) } }.map { $0.split(separator: " ", omittingEmptySubsequences: true).joined(separator: " ") }.joined(separator: "\n")
        show("Your signature", "macOS asks for your finger or password now. It should name this version and the beginning of this checksum:", shown, [])
    }
    func end(_ code: Int32) {
        working = false
        let zip = folder.appendingPathComponent("\(number)/RookTurn-\(number).zip")
        if code == 0, files.fileExists(atPath: zip.path) {
            return show("RookTurn \(number) is made", "It is signed, and the app itself has checked it. Nothing was published.\n\nNow install it from the zip that Finder shows you. What you try is exactly what people will get.", shown, [("Show the zip", { NSWorkspace.shared.activateFileViewerSelecting([zip]) }), quit])
        }
        let why = said.range(of: "Stopped: ", options: .backwards).map { String(said[$0.upperBound...]).trimmingCharacters(in: .whitespacesAndNewlines) } ?? "It ended without saying why. \(said.suffix(300))"
        show("It was not made", "Nothing was changed, and nothing was published. Please send this sentence to your agents:", why, [("Try again", make), quit])
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        title.font = .boldSystemFont(ofSize: 20)
        text.font = .systemFont(ofSize: 14)
        facts.font = .monospacedSystemFont(ofSize: 12, weight: .regular)
        facts.isSelectable = true
        for t in [text, facts] { t.preferredMaxLayoutWidth = 500 }
        for b in [first, second] { b.bezelStyle = .rounded; b.controlSize = .large; b.target = self; b.action = #selector(press) }
        first.keyEquivalent = "\r"
        (busy.style, busy.controlSize) = (.spinning, .small)
        let row = NSStackView(views: [first, second, busy]), all = NSStackView(views: [title, text, facts, row])
        (row.spacing, all.orientation, all.alignment, all.spacing) = (10, .vertical, .leading, 16)
        all.edgeInsets = NSEdgeInsets(top: 28, left: 30, bottom: 28, right: 30)
        all.widthAnchor.constraint(equalToConstant: 560).isActive = true
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 300), styleMask: [.titled], backing: .buffered, defer: false)
        (window.title, window.contentView, window.isReleasedWhenClosed) = ("Make RookTurn \(number)", all, false)
        begin()
        #if TESTING
        first.performClick(nil)
        Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { _ in if !self.working { exit(0) } }
        #else
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        #endif
    }
    func applicationShouldTerminate(_ a: NSApplication) -> NSApplication.TerminateReply { working ? .terminateCancel : .terminateNow }      // half a version is of no use
}

let app = NSApplication.shared, desk = Desk()
app.delegate = desk
#if TESTING
app.setActivationPolicy(.prohibited)
#else
app.setActivationPolicy(.regular)
#endif
app.run()
