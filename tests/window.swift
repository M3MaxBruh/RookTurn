// The app's own window code around an invisible window, driven by test_window.py. One order per line, one answer per line:
//   js CODE          runs it in the page and prints the result as JSON
//   look             the appearance the app asks for: its name, or null for the Mac's own
//   quit YES|NO      what quitting does when every question is answered like this: [goes on, what was asked and shown]
//   poll             looks for news, as the app does every two seconds
//   load             loads the page as the app does, only from its own board
//   goodbye          the last thing the app does before it ends
//   click SELECTOR   a real mouse click in the middle of that element, which the page sees as the owner's
import Cocoa
import WebKit

@main
@MainActor
enum Test {
    static let app = AppDelegate()
    static var window: NSWindow!

    static func say(_ value: Any?) {
        let data = try? JSONSerialization.data(withJSONObject: [value ?? NSNull()])
        print(data.flatMap { String(data: $0, encoding: .utf8) } ?? "[\"?\"]")
        fflush(stdout)
    }

    static func click(_ selector: String) {
        let at = "(() => { const r = document.querySelector(\(selector)).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2] })()"
        app.web.evaluateJavaScript(at) { found, _ in
            guard let p = found as? [Double] else { return say("nothing there") }
            let point = NSPoint(x: p[0], y: Double(window.contentView!.bounds.height) - p[1])
            for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
                let e = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1)!
                window.sendEvent(e)
            }
            say("clicked")
        }
    }

    static func main() {
        NSApplication.shared.setActivationPolicy(.prohibited)
        let config = WKWebViewConfiguration()
        for name in ["dashboard", "approval"] { config.userContentController.add(app, name: name) }
        app.web = WKWebView(frame: NSRect(x: 0, y: 0, width: 1400, height: 900), configuration: config)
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
        app.web.load(URLRequest(url: boardURL))
        Thread.detachNewThread {
            while let line = readLine() {
                let text = String(line.drop { $0 != " " }.dropFirst())
                DispatchQueue.main.async {
                    if line.hasPrefix("click ") { return click(text) }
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
                    app.web.evaluateJavaScript(text) { value, error in say(error == nil ? value : "error: \(error!.localizedDescription)") }
                }
            }
            exit(0)
        }
        NSApplication.shared.run()
    }
}
