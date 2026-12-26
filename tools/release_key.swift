// The keys that say an update is really ours. tools/release.py builds this app, and the maintainer opens it by hand.
//
// Opened by double-click it makes both keys, once:
//   main      in the Secure Enclave of this Mac. main.key is only a handle that no other Mac can use, and each signature asks the person.
//   reserve   for the day this Mac is gone: a file, locked with a password that is typed here and nowhere else.
// With "sign FILE" it signs one update.json's text with main, with "sign-reserve FILE" with the reserve key, and prints the signature.
// It reads version, build and checksum from the very text it signs, and says them when it asks.
import Cocoa
import CommonCrypto
import CryptoKit
import LocalAuthentication
import Security

struct Problem: Error { let text: String }
let folder = Bundle.main.bundleURL.deletingLastPathComponent(), files = FileManager.default
let mainFile = folder.appendingPathComponent("main.key"), publicFile = folder.appendingPathComponent("public.json"), reserveFile = folder.appendingPathComponent("RookTurn reserve key.txt")
let least = 16      // characters of the password

func write(_ data: Data, _ to: URL) throws {
    guard files.createFile(atPath: to.path, contents: data, attributes: [.posixPermissions: 0o600]) else { throw Problem(text: "\(to.lastPathComponent) could not be written.") }
}
func json(_ d: [String: Any]) throws -> Data { try JSONSerialization.data(withJSONObject: d, options: [.prettyPrinted, .sortedKeys]) }

// MARK: The reserve key

func stretched(_ password: String, _ salt: Data, _ rounds: Int) throws -> SymmetricKey {
    var out = [UInt8](repeating: 0, count: 32)
    let text = Array(password.precomposedStringWithCanonicalMapping.utf8).map { Int8(bitPattern: $0) }
    guard CCKeyDerivationPBKDF(CCPBKDFAlgorithm(kCCPBKDF2), text, text.count, [UInt8](salt), salt.count, CCPseudoRandomAlgorithm(kCCPRFHmacAlgSHA256), UInt32(rounds), &out, out.count) == kCCSuccess else { throw Problem(text: "The password could not be used.") }
    return SymmetricKey(data: out)
}
func lock(_ key: P256.Signing.PrivateKey, _ password: String) throws -> Data {
    var salt = Data(count: 32)
    guard salt.withUnsafeMutableBytes({ SecRandomCopyBytes(kSecRandomDefault, 32, $0.baseAddress!) }) == errSecSuccess else { throw Problem(text: "This Mac gave no random numbers.") }
    let rounds = 2_000_000, box = try AES.GCM.seal(key.rawRepresentation, using: stretched(password, salt, rounds)).combined!
    return try json(["what": "The reserve key for RookTurn's updates. Keep it away from the Mac, and its password somewhere else.", "format": 1, "made": ISO8601DateFormatter().string(from: Date()),
                     "how": "AES-256-GCM over the 32 bytes of a P-256 key, with a key from PBKDF2-HMAC-SHA256", "rounds": rounds, "salt": salt.base64EncodedString(), "key": box.base64EncodedString(), "public": key.publicKey.x963Representation.base64EncodedString()])
}
func unlock(_ data: Data, _ password: String) throws -> P256.Signing.PrivateKey {
    guard let d = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], d["format"] as? Int == 1, let rounds = d["rounds"] as? Int, (1...50_000_000).contains(rounds),
          let salt = (d["salt"] as? String).flatMap({ Data(base64Encoded: $0) }), let box = (d["key"] as? String).flatMap({ Data(base64Encoded: $0) }) else { throw Problem(text: "That is not a reserve key.") }
    guard let sealed = try? AES.GCM.SealedBox(combined: box), let raw = try? AES.GCM.open(sealed, using: stretched(password, salt, rounds)) else { throw Problem(text: "The password is not right.") }
    return try P256.Signing.PrivateKey(rawRepresentation: raw)
}

// MARK: The main key

#if TESTING      // no Secure Enclave and nobody to ask
typealias Main = P256.Signing.PrivateKey
func newMain() throws -> Main { Main() }
func oldMain(_ data: Data, _ reason: String) throws -> Main { FileHandle.standardError.write(Data((reason + "\n").utf8)); return try Main(rawRepresentation: data) }
extension Main { var kept: Data { rawRepresentation } }
#else
typealias Main = SecureEnclave.P256.Signing.PrivateKey
func newMain() throws -> Main {
    guard SecureEnclave.isAvailable, let rule = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly, [.privateKeyUsage, .userPresence], nil) else { throw Problem(text: "This Mac has no Secure Enclave, so the key cannot be made here.") }
    return try Main(accessControl: rule)
}
func oldMain(_ data: Data, _ reason: String) throws -> Main {
    let c = LAContext()
    c.localizedReason = reason
    return try Main(dataRepresentation: data, authenticationContext: c)
}
extension Main { var kept: Data { dataRepresentation } }
#endif

/// Makes both, tries both, and keeps them only if both work.
func make(_ password: String) throws {
    guard ![mainFile, publicFile, reserveFile].contains(where: { files.fileExists(atPath: $0.path) }) else { throw Problem(text: "There are keys here already, so nothing was made.") }
    let main = try newMain(), spare = P256.Signing.PrivateKey(), locked = try lock(spare, password), text = Data("A test of the new keys".utf8)
    let one: P256.Signing.ECDSASignature
    do { one = try oldMain(main.kept, "try the new key once").signature(for: text) } catch { throw Problem(text: "It was not confirmed, so no key was kept. You can try again.") }
    guard main.publicKey.isValidSignature(one, for: text), spare.publicKey.isValidSignature(try unlock(locked, password).signature(for: text), for: text) else { throw Problem(text: "The new keys did not work, so none was kept.") }
    do {
        try write(main.kept, mainFile)
        try write(locked, reserveFile)
        try write(json(["main": main.publicKey.x963Representation.base64EncodedString(), "reserve": spare.publicKey.x963Representation.base64EncodedString()]), publicFile)
    } catch {
        [mainFile, reserveFile, publicFile].forEach { try? files.removeItem(at: $0) }
        throw error
    }
}

// MARK: Signing

struct Order {
    let text: Data, says: String
    init(_ file: String) throws {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: file)), let d = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any], d["format"] as? Int == 1,
              let version = d["version"] as? String, version.count < 20, let build = d["build"] as? Int, let sha = d["sha256"] as? String, sha.count == 64 else { throw Problem(text: "That is not the text of an update.") }
        (text, says) = (Data("RookTurn update 1\n".utf8) + data, "RookTurn \(version), build \(build), checksum \(sha.prefix(12))…")
    }
    func out(_ name: String, _ s: P256.Signing.ECDSASignature) { print("{\"key\": \"\(name)\", \"signature\": \"\(s.derRepresentation.base64EncodedString())\"}") }
}

func fail(_ error: Error) -> Never {
    FileHandle.standardError.write(Data((((error as? Problem)?.text ?? "It was not signed: \(error.localizedDescription)") + "\n").utf8))
    exit(1)
}

// MARK: The window

final class Desk: NSObject, NSApplicationDelegate {
    var window: NSWindow!, order: Order?
    let title = NSTextField(labelWithString: ""), text = NSTextField(wrappingLabelWithString: ""), one = NSSecureTextField(), two = NSSecureTextField(), said = NSTextField(wrappingLabelWithString: "")
    let first = NSButton(), second = NSButton(), third = NSButton()
    var does: [() -> Void] = [{}, {}, {}]

    func show(_ t: String, _ x: String, fields: Int, _ buttons: [(String, () -> Void)]) {
        (title.stringValue, text.stringValue, said.stringValue) = (t, x, "")
        (one.isHidden, two.isHidden) = (fields < 1, fields < 2)
        for (i, b) in [first, second, third].enumerated() {
            b.isHidden = i >= buttons.count
            if i < buttons.count { (b.title, does[i], b.isEnabled) = (buttons[i].0, buttons[i].1, true) }
        }
        window.layoutIfNeeded()
        window.setContentSize(window.contentView!.fittingSize)
        if fields > 0 { window.makeFirstResponder(one) }
    }
    @objc func press(_ b: NSButton) { does[[first, second, third].firstIndex(of: b)!]() }

    func build() {
        title.font = .boldSystemFont(ofSize: 20)
        for t in [text, said] { t.font = .systemFont(ofSize: 14); t.preferredMaxLayoutWidth = 500 }
        said.textColor = .systemOrange
        for (f, hint) in [(one, "Password"), (two, "The same password again")] { f.placeholderString = hint; f.font = .systemFont(ofSize: 14); f.widthAnchor.constraint(equalToConstant: 500).isActive = true }
        for b in [first, second, third] { b.bezelStyle = .rounded; b.controlSize = .large; b.target = self; b.action = #selector(press) }
        first.keyEquivalent = "\r"
        let row = NSStackView(views: [first, second, third])
        row.spacing = 10
        let all = NSStackView(views: [title, text, one, two, said, row])
        (all.orientation, all.alignment, all.spacing) = (.vertical, .leading, 16)
        all.edgeInsets = NSEdgeInsets(top: 28, left: 30, bottom: 28, right: 30)
        all.widthAnchor.constraint(equalToConstant: 560).isActive = true
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 560, height: 420), styleMask: [.titled, .closable], backing: .buffered, defer: false)
        (window.title, window.contentView, window.isReleasedWhenClosed) = ("RookTurn Release Key", all, false)
        let edit = NSMenuItem(), menu = NSMenu(title: "Edit"), bar = NSMenu()      // without it, a password cannot be pasted
        menu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        menu.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        edit.submenu = menu
        bar.addItem(edit)
        NSApp.mainMenu = bar
    }

    func begin() {
        if let order = order { return reserve(order) }
        if files.fileExists(atPath: publicFile.path) { return made(again: true) }
        show("Two keys for RookTurn's updates", "With these keys you sign each new version, so that every RookTurn can tell that it came from you.\n\nThe main key stays inside this Mac, and only your finger or your Mac's password can use it.\n\nThe reserve key is for the day this Mac is lost or broken. It is a small file, locked with a password that you choose now. Take four or five random words, or let your password manager make one, with at least \(least) characters. Nobody can reset it, so keep it where you will still find it in some years.\n\nAfter the click, macOS asks for your finger or password once.",
             fields: 2, [("Make the keys", go), ("Quit", { NSApp.terminate(nil) })])
    }
    func go() {
        let a = one.stringValue, b = two.stringValue
        if a != b { said.stringValue = "The two passwords are not the same."; return }
        if a.count < least || Set(a).count < 6 { said.stringValue = "Please take a longer one, with at least \(least) characters."; return }
        first.isEnabled = false
        said.stringValue = "One moment…"
        DispatchQueue.global().async {
            let end = Result { try make(a) }
            DispatchQueue.main.async {
                if case .failure(let e) = end { self.first.isEnabled = true; self.said.stringValue = (e as? Problem)?.text ?? "The keys could not be made."; return }
                (self.one.stringValue, self.two.stringValue) = ("", "")
                self.made(again: false)
            }
        }
    }
    func made(again: Bool) {
        let here = files.fileExists(atPath: reserveFile.path)
        show(again ? "The keys are made" : "Both keys work", here ? "One thing is left, and it matters: bring the reserve key away from this Mac.\n\n1. Either copy the file \"\(reserveFile.lastPathComponent)\" to a USB stick, or click Copy its text and paste it into a secure note in your password manager.\n2. Keep its password somewhere else, not beside it.\n3. Look whether it really arrived. Then put the file on this Mac in the Trash and empty it.\n\nThe file main.key stays where it is. It is of no use on any other Mac." : "The reserve key is no longer in this folder, as it should be. There is nothing to do here.",
             fields: 0, here ? [("Show the file", { NSWorkspace.shared.activateFileViewerSelecting([reserveFile]) }), ("Copy its text", copy), ("Quit", { NSApp.terminate(nil) })] : [("Quit", { NSApp.terminate(nil) })])
    }
    func copy() {
        guard let t = try? String(contentsOf: reserveFile, encoding: .utf8) else { return }
        let item = NSPasteboardItem()
        item.setString(t, forType: .string)
        item.setString("", forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))      // clipboard histories leave it out
        NSPasteboard.general.clearContents()
        NSPasteboard.general.writeObjects([item])
        said.stringValue = "Copied. Paste it into a secure note now."
    }

    func reserve(_ order: Order) {
        show("Sign with the reserve key", "\(order.says)\n\nOnly go on if you have just started this release yourself, and the main key is gone. Type the reserve key's password, then choose its file.", fields: 1, [("Choose the file and sign", {
            let p = NSOpenPanel()
            guard p.runModal() == .OK, let u = p.url, let data = try? Data(contentsOf: u) else { return }
            do { order.out("reserve", try unlock(data, self.one.stringValue).signature(for: order.text)); exit(0) } catch { self.said.stringValue = (error as? Problem)?.text ?? "It was not signed." }
        }), ("Cancel", { exit(1) })])
    }
    func applicationDidFinishLaunching(_ n: Notification) {
        build()
        begin()
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ a: NSApplication) -> Bool { true }
}

let words = Array(CommandLine.arguments.dropFirst()), app = NSApplication.shared, desk = Desk()
do {
    if words.first == "sign", words.count == 2 {
        let order = try Order(words[1])
        guard let kept = try? Data(contentsOf: mainFile) else { throw Problem(text: "There is no main key here. Open RookTurn Release Key first.") }
        order.out("main", try oldMain(kept, "sign \(order.says)").signature(for: order.text))
        exit(0)
    }
    if words.first == "sign-reserve", words.count == 2 { desk.order = try Order(words[1]) }
    #if TESTING
    if words.first == "make" { try make(readLine() ?? ""); exit(0) }
    if words.first == "reserve", words.count == 3 { let o = try Order(words[1]); o.out("reserve", try unlock(Data(contentsOf: URL(fileURLWithPath: words[2])), readLine() ?? "").signature(for: o.text)); exit(0) }
    if words.first == "picture", words.count == 2 {      // what the window shows, without a window
        app.setActivationPolicy(.prohibited); app.appearance = NSAppearance(named: .aqua); desk.build()
        for (n, f) in [("begin", { desk.begin() }), ("made", { desk.made(again: false) })] {
            f(); let v = desk.window.contentView!; v.wantsLayer = true; v.layoutSubtreeIfNeeded(); let r = v.bitmapImageRepForCachingDisplay(in: v.bounds)!; v.cacheDisplay(in: v.bounds, to: r)
            try r.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: words[1] + "/\(n).png"))
        }
        exit(0)
    }
    #endif
} catch { fail(error) }
app.delegate = desk
app.setActivationPolicy(.regular)
app.run()
