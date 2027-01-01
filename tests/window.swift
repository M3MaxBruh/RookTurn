// The app's own window code around an invisible window, driven by test_window.py. One order per line, one answer per line:
//   js CODE          runs it in the page and prints the result as JSON
//   look             the appearance the app asks for: its name, or null for the Mac's own
//   quit YES|NO      what quitting does when every question is answered like this: [goes on, what was asked and shown]
//   poll             looks for news, as the app does every two seconds
//   load             loads the page as the app does, only from its own board
//   goodbye          the last thing the app does before it ends
//   update JSON      a message about updates, as if the page had sent it
//   view             what the page is told about updates
//   tick SECONDS     the look at the clock, as if it were this many seconds since 1970
//   due NOW LOOKED TRIED LATE     whether it would look for a new version, all in seconds since 1970, by the clock of Berlin
//   swap A B         tries to exchange two folders
// With BOARD_TEST_PLACE it is a whole app for test_updates.py: it starts its own board, and takes orders from a file there, because an app that opens itself again has no one at its input.
//   context SELECTOR a real click with the right button there
//   wheel SELECTOR|PIXELS|PHASE|MOMENTUM     one event of a trackpad there. PHASE: 1 begins, 2 goes on, 4 ends. MOMENTUM, after the fingers have left: 1, 2, 3
//   click SELECTOR   a real mouse click in the middle of that element, which the page sees as the owner's
import Cocoa
import WebKit

/// A menu of macOS would open on the screen of whoever runs the tests.
final class Quiet: WKWebView {
    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) { menu.removeAllItems() }
}

/// Intercept working folder requests before they can display a picker or change a grant.
@MainActor
final class TestDashboard: NSObject, WKScriptMessageHandler {
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], body["workspace"] != nil else {
            return Test.app.userContentController(controller, didReceive: message)
        }
        guard message.frameInfo.isMainFrame else { return }
        Test.app.web.callAsyncJavaScript("window.folderRequest = request", arguments: ["request": body],
                                         in: nil, in: .page, completionHandler: nil)
    }
}

@main
@MainActor
enum Test {
    static let app = AppDelegate()
    static var window: NSWindow!

    static func say(_ value: Any?) {
        let data = try? JSONSerialization.data(withJSONObject: [value ?? NSNull()])
        if let place = testing["BOARD_TEST_PLACE"] { return try! data!.write(to: URL(fileURLWithPath: place + "/answer"), options: .atomic) }
        print(data.flatMap { String(data: $0, encoding: .utf8) } ?? "[\"?\"]")
        fflush(stdout)
    }

    static func place(_ selector: String, _ then: @escaping (NSPoint) -> Void) {
        let at = "(() => { const r = document.querySelector(\(selector)).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] })()"
        app.web.evaluateJavaScript(at) { found, _ in
            guard let p = found as? [Double] else { return say("nothing there") }
            then(NSPoint(x: p[0], y: Double(window.contentView!.bounds.height) - p[1]))
        }
    }

    static func click(_ selector: String, _ types: [NSEvent.EventType] = [.leftMouseDown, .leftMouseUp]) {
        place(selector) { point in
            for type in types {
                let e = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!
                window.sendEvent(e)
            }
            say("clicked")
        }
    }

    static func wheel(_ text: String) {
        let part = text.split(separator: "|").map(String.init), n = part.dropFirst().map { Int64($0)! }
        place(part[0]) { point in
            let e = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1, wheel1: Int32(n[0]), wheel2: 0, wheel3: 0)!
            e.setIntegerValueField(.scrollWheelEventIsContinuous, value: 1)
            e.setIntegerValueField(.scrollWheelEventScrollPhase, value: n[1])
            e.setIntegerValueField(.scrollWheelEventMomentumPhase, value: n[2])
            // it belongs to no window, so its place counts from the corner of the screen
            let at = NSEvent(cgEvent: e)!.locationInWindow
            e.location = CGPoint(x: e.location.x + point.x - at.x, y: e.location.y - (point.y - at.y))
            window.contentView!.hitTest(point)!.scrollWheel(with: NSEvent(cgEvent: e)!)      // never posted: only this window gets it
            say("sent")
        }
    }

    static func order(_ line: String, _ text: String) {
        if line.hasPrefix("click ") { return click(text) }
        if line.hasPrefix("context ") { return click(text, [.rightMouseDown, .rightMouseUp]) }
        if line.hasPrefix("wheel ") { return wheel(text) }
        if line.hasPrefix("quit ") {
            var said: [String] = []
            app.confirm = { title, body, yes in said.append("\(title)|\(body)|\(yes)"); return text == "YES" }
            app.busy = { said.append($0 ?? "done") }
            return app.endAgents(asking: true) { go in say([go, said] as [Any]) }
        }
        if line == "load" { app.load(); return say("asked") }
        if line == "poll" { app.poll(); return say("asked") }
        if line == "goodbye" { app.applicationWillTerminate(Notification(name: NSApplication.willTerminateNotification)); return say("gone") }
        if line == "look" { return say(NSApp.appearance?.name.rawValue) }
        if line == "view" { return say(app.updates.view) }
        if line.hasPrefix("update ") { app.updates.handle(try! JSONSerialization.jsonObject(with: Data(text.utf8))); return say("told") }
        if line.hasPrefix("tick ") { app.updates.tick(Date(timeIntervalSince1970: Double(text)!)); return say("asked") }
        if line.hasPrefix("due ") {
            let n = text.split(separator: " ").map { Double($0)! }, at = { Date(timeIntervalSince1970: n[$0]) }
            var c = Calendar(identifier: .gregorian)
            c.timeZone = TimeZone(identifier: "Europe/Berlin")!
            return say(Updater.due(at(0), looked: at(1), tried: at(2), late: n[3], c))
        }
        if line.hasPrefix("swap ") { let two = text.split(separator: "|").map { URL(fileURLWithPath: String($0)) }; return say(Int(exchange(two[0], two[1]))) }
        app.web.evaluateJavaScript(text) { value, error in say(error == nil ? value : "error: \(error!.localizedDescription)") }
    }

    /// A whole app without anything to see. It says in `pids` that it runs and in `views` what the page would be told.
    static func whole(_ place: String) {
        let has = { (name: String) in Bundle.main.url(forResource: name, withExtension: nil) != nil }
        func add(_ file: String, _ text: String) {
            let path = place + "/" + file
            if !FileManager.default.fileExists(atPath: path) { FileManager.default.createFile(atPath: path, contents: nil) }
            let f = FileHandle(forWritingAtPath: path)!
            f.seekToEndOfFile(); f.write(Data((text + "\n").utf8)); f.closeFile()
        }
        add("pids", String(getpid()))
        if has("ends-at-once") { exit(3) }
        if has("hangs") { while true { sleep(60) } }
        if has("mute") { app.updates.told = true }      // its board runs, but it never says that its window shows it
        if has("dies") {      // its board comes up, and then the window is gone
            app.updates.told = true
            Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { _ in ask("api/health", nil, wait: 1) { if ours($0) { exit(4) } } }
        }
        app.busy = { add("said", $0 ?? "done") }
        app.tell = { add("said", $0 + ": " + $1) }
        app.startUpdates()
        app.updates.alert = { add("said", $0 + ": " + $1) }
        app.updates.show = { add("said", $0.absoluteString) }
        let real = app.updates.changed
        app.updates.changed = { view in add("views", String(data: try! JSONSerialization.data(withJSONObject: view), encoding: .utf8)!); real(view) }
        let orders = place + "/order"
        Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { _ in
            guard let line = try? String(contentsOfFile: orders, encoding: .utf8) else { return }
            try? FileManager.default.removeItem(atPath: orders)
            order(line, String(line.drop { $0 != " " }.dropFirst()))
        }
        NSApplication.shared.run()
    }

    static func main() {
        Updater.withoutWindow()
        NSApplication.shared.setActivationPolicy(.prohibited)
        let config = WKWebViewConfiguration()
        config.userContentController.add(TestDashboard(), name: "dashboard")
        config.userContentController.addScriptMessageHandler(MemoryHandler(), contentWorld: .page, name: "memory")
        for name in ["approval", "update"] { config.userContentController.add(app, name: name) }
        app.web = Quiet(frame: NSRect(x: 0, y: 0, width: 1400, height: 900), configuration: config)
        app.web.navigationDelegate = app
        window = NSWindow(contentRect: app.web.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.contentView = app.web
        window.alphaValue = 0
        window.ignoresMouseEvents = true
        window.setFrameOrigin(NSPoint(x: -5000, y: -5000))
        window.orderBack(nil)
        let quiet = NSSelectorFromString("_setWindowOcclusionDetectionEnabled:")      // an invisible window would count as hidden
        if app.web.responds(to: quiet) {
            typealias Set = @convention(c) (AnyObject, Selector, Bool) -> Void
            unsafeBitCast(app.web.method(for: quiet), to: Set.self)(app.web, quiet, false)
        }
        if let place = testing["BOARD_TEST_PLACE"] { return whole(place) }
        app.web.load(URLRequest(url: boardURL))
        Thread.detachNewThread {
            while let line = readLine() {
                let text = String(line.drop { $0 != " " }.dropFirst())
                DispatchQueue.main.async { order(line, text) }
            }
            exit(0)
        }
        NSApplication.shared.run()
    }
}
