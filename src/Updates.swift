// New versions of the app: finds them, checks them, has the work stopped, puts them in place, and goes back if one does not start.
// Everything here ends with the app that is there now, unless each check says yes. docs/CONTRACT.md, "Updates", has the reasons.
import Cocoa
import CryptoKit
import Security

struct Refusal: Error { let why: String }

/// Runs a program without a window and returns how it ended and what it said. code nil: it did not start, or took too long and was ended.
func runs(_ program: String, _ arguments: [String], _ environment: [String: String]? = nil, limit: TimeInterval) -> (code: Int32?, said: String) {
    let p = Process(), out = Pipe()
    p.executableURL = URL(fileURLWithPath: program)
    p.arguments = arguments
    if let environment = environment { p.environment = environment }
    p.standardOutput = out
    p.standardError = FileHandle.nullDevice
    p.standardInput = FileHandle.nullDevice
    guard (try? p.run()) != nil else { return (nil, "") }
    let end = Date() + limit
    while p.isRunning && Date() < end { usleep(20_000) }
    if p.isRunning {
        p.terminate()
        usleep(500_000)
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
        return (nil, "")
    }
    return (p.terminationStatus, String(data: out.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? "")
}

/// Puts one app in the other's place in a single step, so there is never none. The only line that changes what is in Applications. 0, or why not.
func exchange(_ a: URL, _ b: URL) -> Int32 {
    #if TESTING      // a test never leaves its own folder
    let real = { (u: URL) in u.resolvingSymlinksInPath().path }
    guard let own = testing["BOARD_TEST_PLACE"].map({ real(URL(fileURLWithPath: $0)) }), own.count > 8, real(a).hasPrefix(own + "/"), real(b).hasPrefix(own + "/") else { return EXDEV }
    if let no = testing["BOARD_TEST_REFUSE"].flatMap(Int32.init) { return no }
    #endif
    return renamex_np(a.path, b.path, UInt32(RENAME_SWAP)) == 0 ? 0 : errno
}

// MARK: What a release says about itself

struct Release {
    let version: String, macos: String, date: String, file: String, sha256: String
    let build: Int, size: Int
    let notes: [[String: String]]

    static func number(_ text: String) -> [Int]? {
        let parts = text.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 3, parts.allSatisfy({ (1...4).contains($0.count) && $0.allSatisfy { $0.isASCII && $0.isNumber } }) else { return nil }
        return parts.compactMap { Int($0) }
    }
    static func newer(_ a: String, than b: String) -> Bool {
        guard let a = number(a), let b = number(b) else { return false }
        return b.lexicographicallyPrecedes(a)
    }

    /// Only what one of our keys has signed is read at all.
    static func read(_ data: Data) throws -> Release {
        let no = Refusal(why: "The answer from GitHub was not understood.")
        guard data.count <= 65_536, let outer = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], let signed = (outer["signed"] as? String).flatMap({ Data(base64Encoded: $0) }),
              let signatures = outer["signatures"] as? [[String: Any]] else { throw no }
        let keys = about["update_keys"] as? [String: String] ?? [:], text = Data("RookTurn update 1\n".utf8) + signed
        guard signatures.prefix(4).contains(where: { s in
            guard let name = s["key"] as? String, let key = keys[name].flatMap({ Data(base64Encoded: $0) }).flatMap({ try? P256.Signing.PublicKey(x963Representation: $0) }),
                  let mark = (s["signature"] as? String).flatMap({ Data(base64Encoded: $0) }).flatMap({ try? P256.Signing.ECDSASignature(derRepresentation: $0) }) else { return false }
            return key.isValidSignature(mark, for: text)
        }) else { throw Refusal(why: "The new version is not signed by \(about["name"] as? String ?? "us").") }
        guard let d = (try? JSONSerialization.jsonObject(with: signed)) as? [String: Any], d["format"] as? Int == 1, d["app"] as? String == about["id"] as? String,
              let version = d["version"] as? String, number(version) != nil, let build = d["build"] as? Int, build > 0, let macos = d["macos"] as? String, let date = d["date"] as? String,
              let size = d["size"] as? Int, (1...300_000_000).contains(size), let sha = d["sha256"] as? String, sha.count == 64,
              let file = d["file"] as? String, file == "\(about["name"] as? String ?? "")-\(version).zip" else { throw no }
        let notes = (d["notes"] as? [[String: Any]] ?? []).compactMap { n in (n["version"] as? String).flatMap { v in (n["text"] as? String).map { ["version": v, "text": $0] } } }
        return Release(version: version, macos: macos, date: date, file: file, sha256: sha, build: build, size: size, notes: notes)
    }
}

// MARK: Reading from GitHub

/// One request that says nothing about this Mac. Into memory, or into a file. It stops at the limit, and never leaves https.
final class Fetch: NSObject, URLSessionDataDelegate {
    private let limit: Int, file: FileHandle?, done: (Result<Data, Refusal>) -> Void
    private var got = Data(), count = 0, why: String?

    static func allowed(_ url: URL?) -> Bool {
        #if TESTING
        if let u = url, let a = (about["updates"] as? String).flatMap(URL.init), u.scheme == "http", u.host == "127.0.0.1", u.port == a.port { return true }
        #endif
        return url?.scheme == "https"
    }

    @discardableResult init(_ address: String, limit: Int, to file: FileHandle? = nil, _ done: @escaping (Result<Data, Refusal>) -> Void) {
        (self.limit, self.file, self.done) = (limit, file, done)
        super.init()
        guard let url = URL(string: address), Fetch.allowed(url) else {
            done(.failure(Refusal(why: "The address of the updates cannot be used.")))
            return
        }
        let c = URLSessionConfiguration.ephemeral
        c.httpShouldSetCookies = false
        c.httpCookieStorage = nil
        c.urlCredentialStorage = nil
        c.timeoutIntervalForRequest = 30
        c.timeoutIntervalForResource = 1800
        c.httpAdditionalHeaders = ["User-Agent": "RookTurn", "Accept-Language": "*"]
        let session = URLSession(configuration: c, delegate: self, delegateQueue: nil)      // it keeps this object until it is over
        session.dataTask(with: url).resume()
        session.finishTasksAndInvalidate()
    }

    func urlSession(_ s: URLSession, task: URLSessionTask, willPerformHTTPRedirection r: HTTPURLResponse, newRequest: URLRequest, completionHandler go: @escaping (URLRequest?) -> Void) {
        if !Fetch.allowed(newRequest.url) { why = "GitHub sent the app to an address that is not safe." }
        go(why == nil ? newRequest : nil)
    }
    func urlSession(_ s: URLSession, dataTask: URLSessionDataTask, didReceive r: URLResponse, completionHandler go: @escaping (URLSession.ResponseDisposition) -> Void) {
        let code = (r as? HTTPURLResponse)?.statusCode ?? 0
        if why == nil && code != 200 { why = code == 404 ? "There is no release on GitHub." : "GitHub answered with \(code)." }
        if why == nil && r.expectedContentLength > Int64(limit) { why = "GitHub sent more than expected." }
        go(why == nil ? .allow : .cancel)
    }
    func urlSession(_ s: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard why == nil else { return }
        count += data.count
        if count > limit { why = "GitHub sent more than expected." }
        else if let f = file { do { try f.write(contentsOf: data) } catch { why = "The download could not be saved." } }
        else { got.append(data) }
        if why != nil { dataTask.cancel() }
    }
    func urlSession(_ s: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        if let why = why ?? (error == nil ? nil : "GitHub could not be reached.") { return done(.failure(Refusal(why: why))) }
        done(.success(got))
    }
}

// MARK: From one version to the next

/// Used on the main thread. What takes time runs on `line`, one thing after another.
final class Updater: NSObject {
    let name = about["name"] as? String ?? "", version = about["version"] as? String ?? "0.0.0", build = about["build"] as? Int ?? 0
    let app = Bundle.main.bundleURL.resolvingSymlinksInPath(), folder = URL(fileURLWithPath: dataFolder + "/update"), address = about["updates"] as? String ?? ""
    let line = DispatchQueue(label: "updates", qos: .userInitiated), files = FileManager.default
    let late = TimeInterval.random(in: 60...600)      // after midnight, so that not every Mac asks in the same second

    // What the app does for it
    var changed: ([String: Any]) -> Void = { _ in }
    var startBoard: () -> Void = {}
    var leave: () -> Void = {}
    var alert: (String, String) -> Void = { _, _ in }
    var show: (URL) -> Void = { _ in }
    var busy: (String?) -> Void = { _ in }

    private(set) var state = "current"
    private var why = "", problem = "", looking = false, tried = Date.distantPast, pausedUntil = Date.distantPast, turn = 0, atEnd = false, timer: Timer?
    var told = false            // the board knows that this window is open
    private var found: Release?      // the newest one that we signed and that is known here
    private var saved: [String: Any] = [:]      // auto, restart, looked, ready, bad, alerted

    var named: URL { folder.appendingPathComponent("update.json") }
    var record: URL { folder.appendingPathComponent("exchange.json") }      // which exchange was made, for the app that opens next
    var here: URL { folder.appendingPathComponent("started.json") }         // the new app says in it that its window shows the board
    var box: URL { folder.appendingPathComponent("app") }                   // the new app before the exchange, the one before after it
    var fresh: URL { box.appendingPathComponent(name).appendingPathExtension(app.pathExtension) }
    var auto: Bool { saved["auto"] as? Bool ?? false }
    var restart: String { saved["restart"] as? String == "fresh" ? "fresh" : "pick_up" }
    var on: Bool {
        let config = (try? Data(contentsOf: URL(fileURLWithPath: dataFolder + "/config.json"))).flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
        return !address.isEmpty && !(about["update_keys"] as? [String: String] ?? [:]).isEmpty && config?["updates"] as? Bool != false
    }
    var resting: Bool { ["current", "available", "by_hand", "ready", "failed", "blocked", "undone", "updated"].contains(state) }

    static func read(_ file: URL) -> [String: Any] { ((try? Data(contentsOf: file)).flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]) ?? [:] }
    static func write(_ d: [String: Any], _ file: URL) throws { try JSONSerialization.data(withJSONObject: d, options: .sortedKeys).write(to: file, options: .atomic) }
    private func save(_ key: String, _ value: Any) {
        saved[key] = value
        try? files.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try? Updater.write(saved, folder.appendingPathComponent("settings.json"))
    }

    // MARK: The page

    var view: [String: Any] {
        let base = state == "updated" ? Updater.read(record)["from"] as? String ?? version : version, f = found
        let words = ["available": "Update available", "by_hand": "Update available", "downloading": "Downloading update", "ready": "Restart to update", "stopping": "Waiting for agents", "stuck": "An agent could not be closed",
                     "installing": "Installing update", "failed": "Update could not be installed", "blocked": "macOS stopped the update", "undone": "\(f?.version ?? "The new version") did not start, \(version) is back", "updated": "Updated to \(version)"]
        let shown = on || state == "updated" || state == "undone" ? state : "current"
        return ["on": on, "version": version, "state": shown, "new": shown == "current" ? "" : f?.version ?? "", "date": shown == "current" ? "" : f?.date ?? "", "text": words[shown] ?? "", "why": shown == "current" ? "" : why,
                "notes": shown == "current" ? [] : f?.notes.filter { Release.newer($0["version"] ?? "", than: base) } ?? [], "auto": auto, "restart": restart, "looked": saved["looked"] as? Double ?? 0, "problem": problem,
                "can": ["install": ["available", "ready", "failed", "stuck"].contains(shown), "cancel": ["stopping", "stuck"].contains(shown), "close_now": shown == "stopping"]]
    }
    private func now(_ state: String, _ why: String = "") {
        (self.state, self.why) = (state, why)
        changed(view)
    }

    func handle(_ body: Any) {
        guard let m = body as? [String: Any], let what = m["do"] as? String else { return }
        switch what {
        case "install": install()
        case "cancel" where state == "stopping" || state == "stuck": callOff()
        case "close_now" where state == "stopping": tell(["update": "close_now"])
        case "look" where on && resting && !looking: look()
        case "show":
            if state == "blocked" { show(fresh) } else if let url = URL(string: address + "/latest") { show(url) }
        case "dismiss" where ["updated", "undone", "failed", "blocked"].contains(state):
            if state == "updated" || state == "undone" { try? files.removeItem(at: record) }
            rest()
        case "auto":
            guard let yes = m["on"] as? Bool else { return }
            save("auto", yes)
            pausedUntil = .distantPast
            if resting { settle() } else { changed(view) }
        case "restart":
            guard let with = m["with"] as? String, ["pick_up", "fresh"].contains(with) else { return }
            save("restart", with)
            changed(view)
        default: break
        }
    }

    // MARK: Opening the app

    /// Before the board starts. `go` starts it, unless a version that waits is put in place first.
    func start(_ go: @escaping () -> Void) {
        saved = Updater.read(folder.appendingPathComponent("settings.json"))
        found = (try? Data(contentsOf: named)).flatMap { try? Release.read($0) }
        let last = Updater.read(record), undone = last["undone"] as? Bool == true
        if last["build"] as? Int == build { state = "updated" }
        else if undone, last["from_build"] as? Int == build {
            (state, why) = ("undone", "It did not open its window within 90 seconds, so nothing was lost: this is the version from before.")
            save("bad", last["build"] ?? 0)
        } else { try? files.removeItem(at: record) }
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in self?.tick() }
        timer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in self?.tick() }
        let next = { self.settle(); go(); self.tick() }
        guard on, auto, resting, state != "undone", let f = found, waits(f), cannot(f) == nil, saved["bad"] as? Int != f.build else { return next() }
        fetch("api/health", nil, wait: 3) { _, problem in      // nobody is at work only if there is no board
            let nobody = (problem as? URLError)?.code == .cannotConnectToHost
            DispatchQueue.main.async {
                guard nobody else { return next() }
                self.busy("Installing \(self.name) \(f.version)…")
                self.putInPlace(f) { state, why in
                    self.busy(nil)
                    self.pausedUntil = Date() + 86_400
                    (self.state, self.why) = (state, why)
                    next()
                }
            }
        }
    }

    /// The window shows the board. Then the agents that an update stopped may come back, and the version before is not needed any more.
    func shown() {
        guard !told, resting else { return }
        told = true
        order(["update": "started"]) { said in
            guard said != nil else { return self.told = false }
            try? Updater.write(["build": self.build], self.here)
        }
    }

    // MARK: Finding

    static func due(_ now: Date, looked: Date, tried: Date, late: TimeInterval, _ calendar: Calendar = .current) -> Bool {
        let day = calendar.startOfDay(for: now)
        if looked >= day && looked <= now { return false }
        return now >= day + late && !(tried <= now && now.timeIntervalSince(tried) < 3600)      // a clock that was set back does not stop it for long
    }

    func tick(_ now: Date = Date()) {
        guard on, resting, !looking else { return }
        if Updater.due(now, looked: Date(timeIntervalSince1970: saved["looked"] as? Double ?? 0), tried: tried, late: late) { return look(now) }
        if auto, state == "available", pausedUntil != .distantPast, now >= pausedUntil { pausedUntil = .distantPast; rest() }      // the download that failed
    }

    func look(_ now: Date = Date()) {
        (looking, tried) = (true, now)
        Fetch(address + "/latest/download/update.json", limit: 65_536) { answer in
            let read = answer.flatMap { data in Result { (data, try Release.read(data)) }.mapError { $0 as? Refusal ?? Refusal(why: "The answer from GitHub was not understood.") } }
            DispatchQueue.main.async {
                self.looking = false
                guard self.resting else { return self.tried = .distantPast }      // an update is under way: nothing changes beneath it, and the next look comes when it is over
                switch read {
                case .failure(let no): self.problem = no.why
                case .success(let (data, r)):
                    self.problem = ""
                    self.save("looked", now.timeIntervalSince1970)
                    if r.build > self.build, r.build >= self.found?.build ?? 0 {      // never back to one that is older than what is known
                        if r.build != self.found?.build, ["failed", "blocked", "undone", "updated"].contains(self.state) { self.state = "current" }
                        if r.build != self.found?.build { self.pausedUntil = .distantPast }
                        try? data.write(to: self.named, options: .atomic)
                        self.found = r
                    }
                }
                self.settle()
            }
        }
    }

    /// Why this app is only told of the new version and cannot be replaced from here. nil: it can.
    func cannot(_ r: Release) -> String? {
        let need = r.macos.split(separator: ".").compactMap { Int($0) }
        if let major = need.first, !ProcessInfo.processInfo.isOperatingSystemAtLeast(OperatingSystemVersion(majorVersion: major, minorVersion: need.count > 1 ? need[1] : 0, patchVersion: 0)) { return "It needs macOS \(r.macos) or later." }
        if about["release"] as? Bool != true { return "This \(name) was built on this Mac. Build the new version the same way." }
        if app.path.contains("/AppTranslocation/") { return "macOS runs \(name) from a temporary place. Quit it, move it to Applications and open it there." }
        let around = app.deletingLastPathComponent(), keys: Set<URLResourceKey> = [.volumeIdentifierKey, .volumeSupportsSwapRenamingKey]
        if access(around.path, W_OK) != 0 || access(app.path, W_OK) != 0 { return "You may not change the folder that \(name) is in." }
        try? files.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        guard let a = try? around.resourceValues(forKeys: keys), let b = try? folder.resourceValues(forKeys: keys), a.volumeSupportsSwapRenaming == true, let one = a.volumeIdentifier, one.isEqual(b.volumeIdentifier) else { return "\(name) is on a disk where it cannot be replaced in one step." }
        return nil
    }

    func newer(_ r: Release) -> Bool { r.build > build && Release.newer(r.version, than: version) }

    /// Downloaded and checked, and still there. Everything is checked again when it is put in place.
    func waits(_ r: Release) -> Bool {
        newer(r) && saved["ready"] as? Int == r.build && (try? files.attributesOfItem(atPath: folder.appendingPathComponent(r.file).path)[.size] as? Int) == r.size
    }

    /// What the corner says while nothing is being done. A result stays until it was read.
    private func settle() {
        if ["updated", "undone", "failed", "blocked"].contains(state) { return changed(view) }
        rest()
    }
    private func rest() {
        guard on, let f = found, newer(f) else { return now("current") }
        if let no = cannot(f) { return now("by_hand", no) }
        if auto && waits(f) && saved["bad"] as? Int != f.build {
            now("ready")
            if saved["alerted"] as? Int != f.build {
                save("alerted", f.build)
                alert("\(name) \(f.version) is ready", "Click Restart to update in the lower left corner when it suits you.")
            }
            return
        }
        now("available")
        if auto && saved["bad"] as? Int != f.build && Date() >= pausedUntil {      // a bad file is not fetched again and again
            prepare(f) { no in
                if let no = no { self.problem = no }
                self.rest()
            }
        }
    }

    /// A file that was refused is never offered again. The next try fetches it anew.
    private func discard(_ r: Release) {
        try? files.removeItem(at: folder.appendingPathComponent(r.file))
        save("ready", 0)
    }

    // MARK: Accepting

    private func prepare(_ r: Release, _ done: @escaping (String?) -> Void) {
        now("downloading")
        let end = { (no: String?) in DispatchQueue.main.async { if no == nil { self.save("ready", r.build) }; done(no) } }
        let to = folder.appendingPathComponent(r.file), part = to.appendingPathExtension("part")
        for old in (try? files.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? [] where ["zip", "part"].contains(old.pathExtension) { try? files.removeItem(at: old) }
        guard files.createFile(atPath: part.path, contents: nil, attributes: [.posixPermissions: 0o600]), let file = try? FileHandle(forWritingTo: part) else { return end("The download could not be saved.") }
        Fetch("\(address)/download/v\(r.version)/\(r.file)", limit: r.size, to: file) { answer in
            try? file.close()
            if case .failure(let no) = answer {
                try? self.files.removeItem(at: part)
                DispatchQueue.main.async { self.pausedUntil = Date() + 3600 }
                return end(no.why)
            }
            self.line.async {
                do {
                    try self.files.moveItem(at: part, to: to)
                    try self.accept(r)
                    try? self.files.removeItem(at: self.box)
                    end(nil)
                } catch {
                    try? self.files.removeItem(at: to)
                    DispatchQueue.main.async { self.pausedUntil = Date() + 86_400 }
                    try? self.files.removeItem(at: self.box)
                    end((error as? Refusal)?.why ?? "The download could not be saved.")
                }
            }
        }
    }

    /// Every check, from the files on the disk. Afterwards the new app is at `fresh`. The first thing that is wrong ends it.
    func accept(_ r: Release) throws {
        let damaged = Refusal(why: "The download is damaged or not what was announced, so it was not used.")
        guard let data = try? Data(contentsOf: named), let again = try? Release.read(data), again.build == r.build, again.sha256 == r.sha256, newer(again) else { throw damaged }
        if let no = cannot(again) { throw Refusal(why: no) }
        let zip = folder.appendingPathComponent(again.file)
        guard (try? files.attributesOfItem(atPath: zip.path))?[.size] as? Int == again.size, let file = try? FileHandle(forReadingFrom: zip) else { throw damaged }
        var sum = SHA256()
        while let part = try? file.read(upToCount: 1 << 20), !part.isEmpty { sum.update(data: part) }
        try? file.close()
        guard sum.finalize().map({ String(format: "%02x", $0) }).joined() == again.sha256.lowercased() else { throw damaged }

        try? files.removeItem(at: box)
        try files.createDirectory(at: box, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        guard runs("/usr/bin/ditto", ["-x", "-k", "--noextattr", "--noqtn", zip.path, box.path], limit: 120).code == 0, (try? files.contentsOfDirectory(atPath: box.path)) == [fresh.lastPathComponent],
              let all = files.enumerator(at: box, includingPropertiesForKeys: [.isRegularFileKey, .isDirectoryKey, .isSymbolicLinkKey]) else { throw damaged }
        for case let f as URL in all {
            let v = try? f.resourceValues(forKeys: [.isRegularFileKey, .isDirectoryKey, .isSymbolicLinkKey])
            guard let v = v, v.isSymbolicLink != true, v.isRegularFile == true || v.isDirectory == true else { throw damaged }
        }
        let inside = Updater.read(fresh.appendingPathComponent("Contents/Resources/app.json"))
        guard let info = (try? Data(contentsOf: fresh.appendingPathComponent("Contents/Info.plist"))).flatMap({ try? PropertyListSerialization.propertyList(from: $0, format: nil) }) as? [String: Any],
              info["CFBundleIdentifier"] as? String == about["id"] as? String, info["CFBundleShortVersionString"] as? String == again.version, info["CFBundleVersion"] as? String == String(again.build), info["CFBundleExecutable"] as? String == name,
              inside["id"] as? String == about["id"] as? String, inside["version"] as? String == again.version, inside["build"] as? Int == again.build, inside["release"] as? Bool == true,
              inside["data_folder"] as? String == about["data_folder"] as? String, sealed(fresh) else { throw damaged }
        guard opens(fresh, again.build) else { throw Refusal(why: "\(again.version) was tried and does not run on this Mac, so it was not installed.") }
    }

    /// Unchanged since it was signed, for every processor type in it, and with the hardened runtime. Who signed it is known from update.json, not from here.
    private func sealed(_ url: URL) -> Bool {
        var code: SecStaticCode?, info: CFDictionary?
        guard SecStaticCodeCreateWithPath(url as CFURL, [], &code) == errSecSuccess, let code = code,
              SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures | kSecCSCheckNestedCode), nil) == errSecSuccess,
              SecCodeCopySigningInformation(code, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess, let d = info as? [String: Any] else { return false }
        return d[kSecCodeInfoIdentifier as String] as? String == about["id"] as? String && (d[kSecCodeInfoFlags as String] as? UInt32 ?? 0) & 0x10000 != 0
    }

    /// The new version runs here, without a window, a port or an agent, and can read a copy of the board.
    private func opens(_ url: URL, _ build: Int) -> Bool {
        let place = folder.appendingPathComponent("try"), own = testing.filter { ["HOME", "TMPDIR", "USER", "LANG", "BOARD_HOME"].contains($0.key) }
        try? files.removeItem(at: place)
        guard (try? files.createDirectory(at: place, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])) != nil else { return false }
        defer { try? files.removeItem(at: place) }
        let environment = own.merging(["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "BOARD_DATA": place.path]) { $1 }
        func says(_ program: String, _ arguments: [String]) -> Bool {
            let r = runs(program, arguments, environment, limit: 60)
            let d = (try? JSONSerialization.jsonObject(with: Data(r.said.utf8))) as? [String: Any]
            return r.code == 0 && d?["app"] as? String == about["id"] as? String && d?["build"] as? Int == build
        }
        return says(url.appendingPathComponent("Contents/MacOS/\(name)").path, ["--try"])
            && says("/bin/zsh", [url.appendingPathComponent("Contents/Resources/start.sh").path, "--try", dataFolder + "/board.db"])
    }

    // MARK: Stopping the work

    /// Gives the board an order over its private socket. The answer comes on the main thread, nil if it did not get there.
    private func order(_ what: [String: Any], wait: Int = 20, _ done: @escaping ([String: Any]?) -> Void) {
        line.async {
            let said = deliver(what, wait: wait)
            DispatchQueue.main.async { done(said) }
        }
    }

    private func install() {
        guard let f = found, newer(f), cannot(f) == nil else { return }
        if state == "stuck" { atEnd = false; now("stopping"); return tell(["update": "close_now"]) }
        guard ["available", "ready", "failed"].contains(state) else { return }
        let load = {
            self.prepare(f) { no in
                if let no = no { return self.now("failed", no) }
                self.begin()
            }
        }
        guard waits(f) else { return load() }
        now("downloading")
        line.async {      // it may have waited for days: look at it again before anyone is stopped for it
            let good = (try? self.accept(f)) != nil
            try? self.files.removeItem(at: self.box)
            DispatchQueue.main.async {
                if good { return self.begin() }
                self.discard(f)
                load()
            }
        }
    }

    private func begin() {
        atEnd = false
        now("stopping")
        tell(["update": "begin", "with": restart])
    }

    private var closing: Bool { state == "stopping" || state == "stuck" }
    /// The next order while the agents close. What an older one still answers does not count any more.
    private func tell(_ what: [String: Any], after seconds: Double = 0) {
        turn += 1
        let mine = turn
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) {
            guard self.turn == mine, self.closing else { return }
            self.order(what) { said in if self.turn == mine, self.closing { self.heard(said) } }
        }
    }

    /// The board said how far it is.
    private func heard(_ said: [String: Any]?) {
        guard let said = said else { return giveUp("The board did not answer.") }
        if said["wait"] as? Bool == true { now("stopping", said["error"] as? String ?? ""); return tell(["update": "begin", "with": restart], after: 1) }
        guard said["ok"] as? Bool == true else { return giveUp(said["error"] as? String ?? "") }
        let stuck = said["stuck"] as? [String] ?? [], waiting = said["waiting"] as? [String] ?? []
        if stuck.isEmpty && said["closed"] as? Bool == true { return finish() }
        say(stuck.isEmpty ? "stopping" : "stuck", stuck.isEmpty ? waiting : stuck)
        tell(["update": "status"], after: stuck.isEmpty ? 1 : 2)      // one that could not be closed may end a moment later. Then it goes on by itself
    }

    private func say(_ state: String, _ lines: [String]) {
        let text = lines.joined(separator: "\n")
        if (state, text) != (self.state, why) { now(state, text) }
    }

    private func callOff() {
        turn += 1
        state = "current"
        order(["update": "cancel"]) { _ in }
        rest()
    }
    private func giveUp(_ why: String) {
        order(["update": "cancel"]) { _ in }
        now("failed", why)
    }

    private func finish() {
        guard let f = found else { return giveUp("The new version is gone.") }
        turn += 1
        let mine = turn
        if !atEnd { now("installing") }      // each further try at the very end is made without a word
        order(["update": "finish"], wait: 240) { said in
            guard self.turn == mine else { return }      // called off, or Try again was clicked
            if let stuck = said?["stuck"] as? [String] {
                self.atEnd = true
                self.say("stuck", stuck)
                return self.tell(["update": "status"], after: 20)
            }
            guard said?["ok"] as? Bool == true else { return self.giveUp(said?["error"] as? String ?? "The board did not answer.") }
            self.say("installing", [])
            self.line.async {
                self.stop(self.build)
                DispatchQueue.main.async {
                    self.putInPlace(f) { state, why in      // the board opens again, and the agents come back
                        self.told = false
                        self.now(state, why)
                        self.startBoard()
                    }
                }
            }
        }
    }

    /// Ends the board of that build, if it runs. Agents are not part of it. Not on the main thread of the app.
    private func stop(_ build: Int) {
        guard answers(build) else { return }
        let sent = DispatchSemaphore(value: 0)
        ask("api/quit", [:], wait: 5) { _ in sent.signal() }
        sent.wait()
        for _ in 0..<50 where answers(build) { usleep(200_000) }
    }

    /// Whether the board of that build answers now. Not on the main thread.
    private func answers(_ build: Int) -> Bool {
        let sent = DispatchSemaphore(value: 0)
        var yes = false
        ask("api/health", nil, wait: 3) { d in
            yes = d?["app"] as? String == about["id"] as? String && d?["build"] as? Int == build
            sent.signal()
        }
        sent.wait()
        return yes
    }

    // MARK: The exchange

    /// Nobody works and no board runs. Ends this app if it worked; otherwise nothing has changed, and `not` hears which state and why.
    private func putInPlace(_ r: Release, not: @escaping (String, String) -> Void) {
        line.async {
            let back = { (state: String, why: String) in
                try? self.files.removeItem(at: self.record)
                DispatchQueue.main.async { not(state, why) }
            }
            do {
                try self.accept(r)
                try? self.files.removeItem(at: self.here)
                try Updater.write(["from": self.version, "from_build": self.build, "to": r.version, "build": r.build, "place": self.app.path], self.record)
            } catch {
                DispatchQueue.main.async { self.discard(r) }
                return back("failed", (error as? Refusal)?.why ?? "Its files could not be written.")
            }
            let code = exchange(self.fresh, self.app)
            guard code == 0 else {
                return back(code == EPERM || code == EACCES ? "blocked" : "failed", code == EPERM || code == EACCES ? "macOS did not let \(self.name) replace itself. Show in Finder has the new version: quit \(self.name), then drag it to Applications." : "The app could not be replaced (\(code)).")
            }
            let p = Process()      // this very program, from where it is now
            p.executableURL = self.fresh.appendingPathComponent("Contents/MacOS/\(self.name)")
            p.arguments = ["--watch-update", String(getpid())]
            p.standardInput = FileHandle.nullDevice; p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
            guard (try? p.run()) != nil else {
                _ = exchange(self.fresh, self.app)
                return back("failed", "The version before could not stand by, so nothing was changed.")
            }
            DispatchQueue.main.async { self.leave() }
        }
    }

    /// Runs in the version before, without a window: opens the new one, and brings this one back if that does not show the board.
    private func watch(_ window: pid_t) {
        let last = Updater.read(record), awake = { TimeInterval(clock_gettime_nsec_np(CLOCK_UPTIME_RAW)) / 1e9 }      // stands still while the Mac sleeps
        guard let place = (last["place"] as? String).map({ URL(fileURLWithPath: $0) }), let new = last["build"] as? Int else { return }
        var end = awake() + 30
        while kill(window, 0) == 0 && awake() < end { usleep(100_000) }
        open(place)
        #if TESTING
        end = awake() + (testing["BOARD_TEST_WATCH"].flatMap(Double.init) ?? 90)
        #else
        end = awake() + 90
        #endif
        let shows = { Updater.read(self.here)["build"] as? Int == new }
        while awake() < end { if shows() { return }; usleep(200_000) }
        if shows() || (!windows(place).isEmpty && answers(new)) { return }      // slow, but there: nothing is undone. A board alone is not enough, it goes on without a window
        quit(place)
        stop(new)
        try? Updater.write(last.merging(["undone": true]) { $1 }, record)
        if exchange(fresh, place) != 0 { try? Updater.write(last, record) }
        open(place)
    }

    /// The running window programs of the app at that place, by where macOS says their file is now.
    private func windows(_ place: URL) -> [pid_t] {
        let path = place.appendingPathComponent("Contents/MacOS/\(name)").resolvingSymlinksInPath().path
        var all = [pid_t](repeating: 0, count: 20_000), buffer = [CChar](repeating: 0, count: 4096)
        let count = min(all.count, max(0, Int(proc_listallpids(&all, Int32(all.count * MemoryLayout<pid_t>.size)))))
        return all[..<count].filter { $0 > 0 && $0 != getpid() && proc_pidpath($0, &buffer, UInt32(buffer.count)) > 0 && URL(fileURLWithPath: String(cString: buffer)).resolvingSymlinksInPath().path == path }
    }

    private func open(_ url: URL) {
        #if TESTING      // no Dock, no Launch Services
        let p = Process()
        p.executableURL = url.appendingPathComponent("Contents/MacOS/\(name)")
        p.standardInput = FileHandle.nullDevice; p.standardOutput = FileHandle.nullDevice; p.standardError = FileHandle.nullDevice
        try? p.run()
        #else
        let own = testing.filter { $0.key.hasPrefix("BOARD_") }.flatMap { ["--env", "\($0.key)=\($0.value)"] }      // only a test copy has any
        _ = runs("/usr/bin/open", ["-n"] + own + [url.path], limit: 30)
        #endif
    }

    /// Asks the window that never came up to quit, and ends it if it does not. It has shown nothing, and agents are not part of it.
    private func quit(_ place: URL) {
        for pid in windows(place) { if let a = NSRunningApplication(processIdentifier: pid) { a.terminate() } else { kill(pid, SIGTERM) } }
        for _ in 0..<100 where !windows(place).isEmpty { usleep(100_000) }
        for pid in windows(place) { kill(pid, SIGKILL) }
    }

    /// What this program does without a window. Ends the program if it was started for one of these.
    static func withoutWindow() {
        let a = CommandLine.arguments
        if a.contains("--try") {
            print("{\"app\": \"\(about["id"] as? String ?? "")\", \"build\": \(about["build"] as? Int ?? 0)}")
            exit(0)
        }
        if let i = a.firstIndex(of: "--watch-update"), a.count > i + 1, let window = pid_t(a[i + 1]) {
            Updater().watch(window)
            exit(0)
        }
    }
}
