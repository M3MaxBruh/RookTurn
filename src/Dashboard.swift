// The dashboard's Mac window: Dock icon, badge, menus and folder picker.
// The board itself is server.py; this shows it and keeps it running.
// Built by build.sh. The name and port come from app.json, which the server and the scripts read too.
import Cocoa
import UserNotifications
import WebKit

let about: [String: Any] = {
    guard let file = Bundle.main.url(forResource: "app", withExtension: "json"), let data = try? Data(contentsOf: file) else { return [:] }
    return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
}()
let testing = ProcessInfo.processInfo.environment
let testCopy = testing["BOARD_DATA"] != nil || testing["BOARD_HOME"] != nil      // it says so in its name
let appName = (about["name"] as? String ?? "Dashboard") + (testCopy ? " TEST" : "")
let boardURL = URL(string: "http://127.0.0.1:\(testing["BOARD_PORT"].flatMap(Int.init) ?? about["port"] as? Int ?? 0)/")!

/// Asks the program at the board's address. The answer arrives on another thread. body nil: only reads.
func ask(_ path: String, _ body: [String: Any]?, wait: TimeInterval, _ done: @escaping ([String: Any]?) -> Void) { fetch(path, body, wait: wait) { said, _ in done(said) } }

func fetch(_ path: String, _ body: [String: Any]?, wait: TimeInterval, _ done: @escaping ([String: Any]?, Error?) -> Void) {
    var request = URLRequest(url: boardURL.appendingPathComponent(path))
    request.timeoutInterval = wait
    if let body = body {
        request.httpMethod = "POST"
        request.setValue("1", forHTTPHeaderField: "X-Board")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(withJSONObject: body)
    }
    direct.dataTask(with: request) { data, _, error in done(data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any], error) }.resume()
}
let direct: URLSession = {      // no proxy, nothing kept
    let c = URLSessionConfiguration.ephemeral
    c.connectionProxyDictionary = [:]
    return URLSession(configuration: c)
}()

/// Whether an answer came from this very app's board. Anything else can hold the port, another build too.
func ours(_ said: [String: Any]?) -> Bool {
    guard let said = said, let id = about["id"] as? String, let build = about["build"] as? Int else { return false }
    return said["app"] as? String == id && said["build"] as? Int == build
}

let dataFolder = testing["BOARD_DATA"] ?? NSHomeDirectory() + "/Library/Application Support/" + (about["data_folder"] as? String ?? "Dashboard")
/// Where the board takes approvals, updates, working folders and Memory from this window.
let answersPath = dataFolder + "/run/answers.sock"

/// Hands one answer to the board over its private socket, and returns what the board said. Nil if it could not be delivered.
/// The board says first which port it serves. If the page on show came from another one, it is not the board's page, so nothing is sent.
func deliver(_ answer: [String: Any], wait: Int = 20) -> [String: Any]? {
    let fd = socket(AF_UNIX, SOCK_STREAM, 0)
    guard fd >= 0 else { return nil }
    defer { close(fd) }
    var limit = timeval(tv_sec: wait, tv_usec: 0), one: Int32 = 1
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size))
    var at = sockaddr_un()
    at.sun_family = sa_family_t(AF_UNIX)
    let path = Array(answersPath.utf8)
    guard path.count < MemoryLayout.size(ofValue: at.sun_path) else { return nil }
    withUnsafeMutableBytes(of: &at.sun_path) { $0.copyBytes(from: path) }
    let joined = withUnsafePointer(to: &at) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
    guard joined == 0 else { return nil }

    // Each exchange has exactly one line in each direction. Require its terminator
    // within the byte budget and decode only after all UTF-8 bytes have arrived.
    func line(limit: Int = 100_000, overflow: [String: Any]? = nil) -> [String: Any]? {
        var got = Data(), buffer = [UInt8](repeating: 0, count: 16_384)
        while got.count < limit {
            let capacity = min(buffer.count, limit - got.count)
            let n = read(fd, &buffer, capacity)
            if n < 0 && errno == EINTR { continue }
            guard n > 0 else { return nil }
            if let end = buffer[..<n].firstIndex(of: 10) {
                guard end == n - 1 else { return nil }
                got.append(contentsOf: buffer[..<end])
                return (try? JSONSerialization.jsonObject(with: got)) as? [String: Any]
            }
            got.append(contentsOf: buffer[..<n])
        }
        return overflow
    }
    guard let hello = line(), hello["port"] as? Int == boardURL.port, let once = hello["once"] as? String else { return nil }
    var out = answer
    out["once"] = once
    guard var data = try? JSONSerialization.data(withJSONObject: out) else { return nil }
    data.append(10)
    let sent = data.withUnsafeBytes { bytes -> Bool in
        var offset = 0
        while offset < bytes.count {
            let n = write(fd, bytes.baseAddress!.advanced(by: offset), bytes.count - offset)
            if n < 0 && errno == EINTR { continue }
            guard n > 0 else { return false }
            offset += n
        }
        return true
    }
    guard sent else { return nil }
    if answer.count == 1, answer["memory"] != nil {
        return line(limit: 4 * 1024 * 1024, overflow: ["ok": false, "error": "The memory reply was too large. Try a narrower search."])
    }
    return line()
}

/// This handler returns plain values through WebKit's Promise, never JavaScript source.
@MainActor
final class MemoryHandler: NSObject, WKScriptMessageHandlerWithReply {
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        let origin = message.frameInfo.securityOrigin
        guard message.name == "memory", message.frameInfo.isMainFrame,
              origin.`protocol` == boardURL.scheme, origin.host == boardURL.host, origin.port == boardURL.port,
              let page = message.webView?.url, page.scheme == boardURL.scheme, page.host == boardURL.host, page.port == boardURL.port,
              let request = message.body as? [String: Any], request.count == 2,
              let action = request["action"] as? String,
              ["list", "add", "edit", "share", "forget", "setup"].contains(action),
              let data = request["data"] as? [String: Any] else {
            replyHandler(["ok": false, "error": "The Mac window refused this memory request."], nil)
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            // Never promote page-supplied keys to the private socket envelope.
            let envelope: [String: Any] = ["memory": ["action": action, "data": data]]
            let response = JSONSerialization.isValidJSONObject(envelope) ? deliver(envelope) : nil
            DispatchQueue.main.async {
                replyHandler(response ?? ["ok": false, "error": "The Mac window couldn’t confirm the result. Check Memory before trying again."], nil)
            }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, UNUserNotificationCenterDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var timer: Timer?
    var waiting = 0             // decisions and To Dos waiting for the owner
    var starting = false
    var seen = Int(Date().timeIntervalSince1970 * 1000)     // newest alert already shown; older ones are never repeated
    var wanted: Int?            // project to open once the page is ready
    var awake: NSObjectProtocol?
    var looking = false
    var leaving = false         // the app is quitting, or asking whether to
    var wait: NSPanel?
    let updates = Updater()
    var replaced = false        // a new version is in this app's place, and opens as soon as this one is gone

    /// Set this early, so a click that opens the app is delivered too.
    func applicationWillFinishLaunching(_ note: Notification) {
        UNUserNotificationCenter.current().delegate = self
        dress("dark")       // the page says which one it really is as soon as it loads
    }

    /// The title bar and the app's own panels follow the page: "dark", "light", or "auto" for whatever the Mac uses.
    func dress(_ theme: String) {
        switch theme {
        case "dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        case "light": NSApp.appearance = NSAppearance(named: .aqua)
        case "auto": NSApp.appearance = nil
        default: break
        }
    }

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        let config = WKWebViewConfiguration()
        config.userContentController.add(self, name: "dashboard")
        config.userContentController.add(self, name: "approval")
        config.userContentController.add(self, name: "update")
        config.userContentController.addScriptMessageHandler(MemoryHandler(), contentWorld: .page, name: "memory")
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self

        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let size = NSSize(width: min(1720, screen.width), height: min(1000, screen.height - 30))
        window = NSWindow(contentRect: NSRect(origin: .zero, size: size),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = appName
        window.minSize = NSSize(width: 900, height: 620)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("Dashboard")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        // macOS asks once. If the answer is no, the page and the Dock bounce still tell the owner.
        // A test copy does not ask: the answer would count for the real app.
        if !testCopy { UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .badge]) { _, _ in } }
        // Without this, macOS slows the timer while the window is hidden and alerts arrive late.
        awake = ProcessInfo.processInfo.beginActivity(options: .userInitiatedAllowingIdleSystemSleep, reason: "Watching for alerts")
        startUpdates()
        timer = Timer.scheduledTimer(timeInterval: 2, target: self, selector: #selector(poll), userInfo: nil, repeats: true)
    }

    /// Starts the board too, unless a new version that waits is put in place first.
    func startUpdates() {
        updates.changed = { view in
            guard self.web.url != nil, let data = try? JSONSerialization.data(withJSONObject: view), let text = String(data: data, encoding: .utf8) else { return }
            self.web.evaluateJavaScript("window.updateChanged?.(\(text))", completionHandler: nil)
        }
        updates.startBoard = { self.startBoard() }
        updates.leave = { self.replaced = true; NSApp.terminate(nil) }
        updates.busy = { self.busy($0) }
        updates.show = { url in if url.isFileURL { NSWorkspace.shared.activateFileViewerSelecting([url]) } else { self.openOutside(url) } }
        updates.alert = { title, body in
            let content = UNMutableNotificationContent()
            (content.title, content.body) = (title, body)
            if !testCopy { UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "update", content: content, trigger: nil)) }
        }
        updates.start { self.startBoard() }
    }

    // MARK: The board

    /// Runs start.sh, which starts the board or does nothing if it is already running.
    func startBoard() {
        if starting { return }
        starting = true
        let script = Bundle.main.resourceURL!.appendingPathComponent("start.sh").path
        DispatchQueue.global(qos: .userInitiated).async {
            let p = Process()
            let out = Pipe()
            p.executableURL = URL(fileURLWithPath: "/bin/zsh")
            p.arguments = [script]
            p.standardOutput = out
            p.standardError = out
            var problem = ""
            do {
                try p.run()
                let data = out.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                if p.terminationStatus != 0 { problem = String(data: data, encoding: .utf8) ?? "" }
                if p.terminationStatus != 0 && problem.isEmpty { problem = "The board stopped while starting." }
            } catch {
                problem = error.localizedDescription
            }
            let failure = problem
            DispatchQueue.main.async {
                self.starting = false
                if failure.isEmpty {
                    if self.web.url == nil { self.load() } else if !self.web.isLoading { self.updates.shown() }
                } else {
                    self.tell("The dashboard could not start", failure)
                }
            }
        }
    }

    @objc func poll() {
        ask("api/badge", nil, wait: 2) { json in
            guard ours(json) else { return }
            let count = json?["waiting"] as? Int
            let notices = json?["notices"] as? [[String: Any]] ?? []
            DispatchQueue.main.async {
                guard let count = count else { return }
                if count > self.waiting && !NSApp.isActive { NSApp.requestUserAttention(.informationalRequest) }
                self.waiting = count
                NSApp.dockTile.badgeLabel = count > 0 ? String(count) : nil
                self.post(notices)
            }
        }
    }

    // MARK: Alerts

    func post(_ notices: [[String: Any]]) {
        for n in notices {
            guard let id = n["id"] as? Int, id > seen else { continue }
            seen = id
            let content = UNMutableNotificationContent()
            content.title = n["title"] as? String ?? appName
            content.body = n["body"] as? String ?? ""
            if let project = n["project"] as? Int {
                content.userInfo = ["project": project]
                content.threadIdentifier = "project-\(project)"
            }
            UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "notice-\(id)", content: content, trigger: nil))
        }
    }

    /// Show alerts even while the app is in front; they may be about another project.
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent note: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        let clicked = response.actionIdentifier == UNNotificationDefaultActionIdentifier
        let project = response.notification.request.content.userInfo["project"] as? Int
        DispatchQueue.main.async {
            if clicked { self.bringForward(project) }
            done()
        }
    }

    /// Brings the window back from hidden, closed or minimised, and opens a project if one is given.
    func bringForward(_ project: Int? = nil) {
        if let project = project { wanted = project }
        guard window != nil else { return }         // still launching; the window opens by itself
        NSApp.unhide(nil)
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        openWanted()
    }

    func openWanted() {
        guard let id = wanted, web.url != nil, !web.isLoading else { return }
        wanted = nil
        web.evaluateJavaScript("if (!state.projects.length || state.projects.some(p => p.id === \(id))) selectProject(\(id))", completionHandler: nil)
    }

    /// Asks our own board, and answers on the main thread. Nil if something else is there, or nothing.
    func board(_ path: String, wait: TimeInterval, _ done: @escaping ([String: Any]?) -> Void) {
        ask("api/health", nil, wait: 5) { found in
            guard ours(found) else { return DispatchQueue.main.async { done(nil) } }
            ask(path, [:], wait: wait) { said in DispatchQueue.main.async { done(said) } }
        }
    }

    /// Shows the page once it is our board that answers. Until then it keeps looking.
    func load() {
        if looking { return }
        looking = true
        ask("api/health", nil, wait: 5) { found in
            DispatchQueue.main.async {
                self.looking = false
                if ours(found) { self.web.load(URLRequest(url: boardURL)) } else { DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.load() } }
            }
        }
    }

    func webView(_ view: WKWebView, didFinish nav: WKNavigation!) {
        openWanted()
        updates.changed(updates.view)
        updates.shown()
    }

    // MARK: Page

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        let from = message.frameInfo.securityOrigin
        guard message.frameInfo.isMainFrame, from.`protocol` == boardURL.scheme, from.host == boardURL.host, from.port == boardURL.port else { return }
        if message.name == "approval" { return approve(message.body) }
        if message.name == "update" { return updates.handle(message.body) }
        guard message.name == "dashboard" else { return }
        if let body = message.body as? [String: Any] {
            if let theme = body["theme"] as? String { return dress(theme) }
            if let action = body["workspace"] as? String { return workspace(action, body) }
            return
        }
        guard message.body as? String == "choose-folder" else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = "Choose"
        panel.message = "Choose the project folder"
        panel.beginSheetModal(for: window) { answer in
            let path = answer == .OK ? (panel.url?.path ?? "") : ""
            guard let data = try? JSONSerialization.data(withJSONObject: [path]), let list = String(data: data, encoding: .utf8) else { return }
            self.web.evaluateJavaScript("folderChosen(\(list)[0])", completionHandler: nil)
        }
    }

    /// Parse a strict integer from a JavaScript message dictionary without accepting booleans.
    func strictInt(_ value: Any?) -> Int? {
        guard let num = value as? NSNumber, CFGetTypeID(num) != CFBooleanGetTypeID() else { return nil }
        let d = num.doubleValue
        guard d.isFinite, d.rounded() == d, d >= Double(Int.min), d <= Double(Int.max) else { return nil }
        return num.intValue
    }

    /// JSON-safe main-frame callback for trusted Gemini working folder operations.
    func workspaceReply(_ payload: [String: Any]) {
        guard let current = self.web.url, current.scheme == boardURL.scheme, current.host == boardURL.host, current.port == boardURL.port else { return }
        guard let data = try? JSONSerialization.data(withJSONObject: payload), var text = String(data: data, encoding: .utf8) else { return }
        text = text.replacingOccurrences(of: "\u{2028}", with: "\\u2028").replacingOccurrences(of: "\u{2029}", with: "\\u2029")
        self.web.evaluateJavaScript("window.workspaceAnswered?.(\(text))", completionHandler: nil)
    }

    /// Add or remove a trusted working folder for Gemini on one project. Add always picks via NSOpenPanel and ignores any path from JavaScript.
    func workspace(_ action: String, _ body: [String: Any]) {
        guard let project = strictInt(body["project"]), project > 0 else { return }
        if action == "add" {
            if window.attachedSheet != nil {
                return workspaceReply(["project": project, "ok": false, "error": "Finish choosing a folder first.", "cancelled": false])
            }
            let panel = NSOpenPanel()
            panel.canChooseDirectories = true
            panel.canChooseFiles = false
            panel.canCreateDirectories = false
            panel.allowsMultipleSelection = false
            panel.resolvesAliases = true
            panel.prompt = "Trust Folder"
            panel.message = "Choose an extra working folder for Gemini in this project.\nGemini may read, edit, and load project settings or tools from this folder on its next launch or reconnect. Only choose folders you trust."
            panel.beginSheetModal(for: window) { answer in
                guard answer == .OK, let path = panel.url?.path, !path.isEmpty else {
                    return self.workspaceReply(["project": project, "ok": false, "error": "", "cancelled": true])
                }
                DispatchQueue.global(qos: .userInitiated).async {
                    let said = deliver(["workspace": "add", "project": project, "path": path])
                    let reply: [String: Any] = [
                        "project": project,
                        "ok": said?["ok"] as? Bool ?? false,
                        "error": said?["error"] as? String ?? (said == nil ? "The choice did not reach the board, so nothing was changed." : ""),
                        "cancelled": false,
                    ]
                    DispatchQueue.main.async { self.workspaceReply(reply) }
                }
            }
            return
        }
        if action == "remove" {
            guard let path = body["path"] as? String, !path.isEmpty else {
                return workspaceReply(["project": project, "ok": false, "error": "Choose a folder to remove.", "cancelled": false])
            }
            DispatchQueue.global(qos: .userInitiated).async {
                let said = deliver(["workspace": "remove", "project": project, "path": path])
                let reply: [String: Any] = [
                    "project": project,
                    "ok": said?["ok"] as? Bool ?? false,
                    "error": said?["error"] as? String ?? (said == nil ? "The request did not reach the board, so nothing was changed." : ""),
                    "cancelled": false,
                ]
                DispatchQueue.main.async { self.workspaceReply(reply) }
            }
            return
        }
        workspaceReply(["project": project, "ok": false, "error": "Unknown workspace action.", "cancelled": false])
    }

    /// Allow or Deny was clicked. The page hears whether it counted.
    func approve(_ body: Any) {
        guard let m = body as? [String: Any], let project = m["project"] as? Int, let num = m["num"] as? Int, let answer = m["answer"] as? String else { return }
        DispatchQueue.global(qos: .userInitiated).async {
            let said = deliver(["project": project, "num": num, "answer": answer, "mark": m["mark"] as? String ?? ""])
            let reply = said ?? ["project": project, "num": num, "ok": false, "error": "The answer did not reach the board, so nothing was allowed. Click Show and answer in the agent's window."]
            guard let data = try? JSONSerialization.data(withJSONObject: reply), let text = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async { self.web.evaluateJavaScript("approvalAnswered(\(text))", completionHandler: nil) }
        }
    }

    /// The window shows the board and nothing else. A link somewhere else opens in the default browser, and only when clicked.
    func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if url.scheme == boardURL.scheme && url.host == boardURL.host && url.port == boardURL.port && action.targetFrame != nil { return decisionHandler(.allow) }
        if action.navigationType == .linkActivated { openOutside(url) }
        decisionHandler(.cancel)
    }

    func webView(_ view: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if action.navigationType == .linkActivated, let url = action.request.url { openOutside(url) }
        return nil
    }

    func openOutside(_ url: URL) {
        if url.scheme == "https" { NSWorkspace.shared.open(url) }
    }

    func webView(_ view: WKWebView, didFailProvisionalNavigation nav: WKNavigation!, withError error: Error) {
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { self.load() }
    }

    func webViewWebContentProcessDidTerminate(_ view: WKWebView) {
        load()
    }

    // MARK: Window and app

    /// Closing the window hides it. The board keeps running and the Dock icon brings it back.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        bringForward()
        startBoard()
        return true
    }

    /// Quitting ends every agent this app started. It asks first, unless nothing runs or the person is logging out.
    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        if replaced { return .terminateNow }
        if leaving { return .terminateCancel }
        leaving = true
        let event = NSAppleEventManager.shared().currentAppleEvent
        let loggingOut = event?.attributeDescriptor(forKeyword: AEKeyword(0x7768_793F)) != nil      // 'why?'
        endAgents(asking: !loggingOut) { go in
            self.leaving = go
            NSApp.reply(toApplicationShouldTerminate: go)
        }
        return .terminateLater
    }

    /// done(true) when the app may quit. With nothing to ask, the board still ends whatever is just opening and keeps local agents from starting by themselves next time.
    func endAgents(asking: Bool, then done: @escaping (Bool) -> Void) {
        let main = { (go: Bool) in DispatchQueue.main.async { done(go) } }
        fetch("api/health", nil, wait: 5) { found, problem in
            let nobody = (problem as? URLError)?.code == .cannotConnectToHost
            if nobody || (problem == nil && !ours(found)) { return main(true) }      // the board is not running, or another program has its place and gets nothing
            guard ours(found) else { return DispatchQueue.main.async { self.unsure("The board did not answer.", asking, done) } }
            ask("api/quit-plan", [:], wait: 10) { plan in DispatchQueue.main.async { self.end(plan, asking, done) } }
        }
    }

    func end(_ plan: [String: Any]?, _ asking: Bool, _ done: @escaping (Bool) -> Void) {
        let count = plan?["count"] as? Int ?? -1
        if asking {
            guard count >= 0 else { return unsure(plan?["error"] as? String ?? "The board did not answer.", asking, done) }
            if count > 0 && !confirm(plan?["title"] as? String ?? "Quit \(appName)?", plan?["text"] as? String ?? "", "Quit and end agents") { return done(false) }
        }
        busy(count > 0 ? "Ending \(count == 1 ? "1 agent" : "\(count) agents")…" : "Quitting…")
        board("api/end-all", wait: 180) { said in
            self.busy(nil)
            let stuck = said?["stuck"] as? [String] ?? [said?["error"] as? String ?? "The board did not answer."]
            if stuck.isEmpty || !asking { return done(true) }
            done(self.confirm("Not every agent ended", stuck.joined(separator: "\n\n") + "\n\nIf you quit anyway, they keep running and cannot reach the board until you open \(appName) again.", "Quit anyway"))
        }
    }

    /// Our own board could not say what runs. That is not the same as nothing.
    func unsure(_ problem: String, _ asking: Bool, _ done: (Bool) -> Void) {
        done(!asking || confirm("The running agents could not be checked", problem + "\n\nIf you quit anyway, agents may keep running.", "Quit anyway"))
    }

    /// Return goes on, Escape cancels. Replaced only in tests.
    lazy var confirm: (String, String, String) -> Bool = { title, text, yes in
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.addButton(withTitle: yes)
        alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal() == .alertFirstButtonReturn
    }

    /// A small panel with a spinner while agents end, which can take some seconds.
    lazy var busy: (String?) -> Void = { text in
        self.wait?.close()
        self.wait = nil
        guard let text = text else { return }
        let spinner = NSProgressIndicator(), label = NSTextField(labelWithString: text)
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.startAnimation(nil)
        let row = NSStackView(views: [spinner, label])
        row.spacing = 10
        row.edgeInsets = NSEdgeInsets(top: 22, left: 26, bottom: 22, right: 26)
        let panel = NSPanel(contentRect: NSRect(origin: .zero, size: row.fittingSize), styleMask: [.titled], backing: .buffered, defer: false)
        panel.title = appName
        panel.isReleasedWhenClosed = false
        panel.contentView = row
        panel.center()
        panel.makeKeyAndOrderFront(nil)
        self.wait = panel
    }

    func applicationWillTerminate(_ note: Notification) {
        let sent = DispatchSemaphore(value: 0)
        ask("api/health", nil, wait: 2) { found in
            guard ours(found) else { sent.signal(); return }
            ask("api/quit", [:], wait: 2) { _ in sent.signal() }
        }
        _ = sent.wait(timeout: .now() + 4)
    }

    /// Replaced only in tests.
    lazy var tell: (String, String) -> Void = { title, text in
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = text
        alert.runModal()
    }

    @objc func reload() { load() }

    @objc func showWindow() { bringForward() }

    func buildMenu() {
        let name = appName
        let bar = NSMenu()

        func menu(_ title: String) -> NSMenu {
            let item = NSMenuItem()
            let menu = NSMenu(title: title)
            item.submenu = menu
            bar.addItem(item)
            return menu
        }

        let app = menu(name)
        app.addItem(withTitle: "About \(name)", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Hide \(name)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let others = app.addItem(withTitle: "Hide Others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        others.keyEquivalentModifierMask = [.command, .option]
        app.addItem(withTitle: "Show All", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Quit \(name)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let edit = menu("Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let view = menu("View")
        view.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r").target = self
        let full = view.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        full.keyEquivalentModifierMask = [.command, .control]

        let win = menu("Window")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        win.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: "Show Dashboard", action: #selector(showWindow), keyEquivalent: "0").target = self

        NSApp.mainMenu = bar
        NSApp.windowsMenu = win
    }
}

#if !TESTING && !NOMAIN      // tests/window.swift and tools/release_check.swift have a main of their own
@main
@MainActor
enum Main {
    static let delegate = AppDelegate()     // NSApplication only borrows its delegate, so keep it here

    static func main() {
        Updater.withoutWindow()
        let app = NSApplication.shared
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        app.run()
    }
}
#endif
