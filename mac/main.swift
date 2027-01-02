// Multi-MP3 on a Mac: an icon in the menu bar that runs the web page and opens it. What
// tray.ps1 and the installer are on Windows.
//
// The app carries the code and copies it to ~/Library/Application Support/Multi-MP3, where
// setup.sh fetches Python and the rest. It can't work inside itself: an update replaces the
// app, and macOS runs one that was just downloaded from a read-only place.
//
//   open Multi-MP3.app --args --hidden --music FOLDER      (for mac/try.sh)

import AppKit
import ServiceManagement
import UserNotifications

let name = "Multi-MP3"
let port: UInt16 = 8080
let page = URL(string: "http://localhost:\(port)")!
let files = FileManager.default
let home = files.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Multi-MP3")
let appVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
let stamp = home.appendingPathComponent(".mac-app")     // the version that is set up there; src/new_version.py looks for it

func inHome(_ path: String) -> URL { home.appendingPathComponent(path) }

func argument(after option: String) -> String? {
    let all = CommandLine.arguments
    guard let at = all.firstIndex(of: option), at + 1 < all.count else { return nil }
    return all[at + 1]
}

/// Does something listen on our port? On this computer that is known at once.
func answers() -> Bool {
    let s = socket(AF_INET, SOCK_STREAM, 0)
    guard s >= 0 else { return false }
    defer { close(s) }
    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET)
    address.sin_port = port.bigEndian
    address.sin_addr.s_addr = inet_addr("127.0.0.1")
    return withUnsafePointer(to: &address) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            connect(s, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
        }
    }
}

struct SetupError: Error { let text: String }

/// The code from inside the app, or from a newer one, then setup.sh. Takes minutes, so never on the main thread.
func setUp(from newer: URL? = nil, version: String = appVersion, music: String?, say: @escaping (String) -> Void) throws {
    guard let packed = newer ?? Bundle.main.resourceURL?.appendingPathComponent("app") else { return }
    try files.createDirectory(at: home, withIntermediateDirectories: true)
    // Without it, one that is cut short is done again. Only what the app brought is replaced:
    // links.txt and .env are never in it
    try? files.removeItem(at: stamp)
    for item in try files.contentsOfDirectory(at: packed, includingPropertiesForKeys: nil) {
        let target = inHome(item.lastPathComponent)
        if files.fileExists(atPath: target.path) { try files.removeItem(at: target) }
        try files.copyItem(at: item, to: target)
    }

    let setup = Process(), output = Pipe()
    setup.executableURL = URL(fileURLWithPath: "/bin/bash")
    setup.arguments = [inHome("setup.sh").path] + (music.map { ["--music", $0] } ?? [])
    setup.currentDirectoryURL = home
    setup.standardInput = FileHandle.nullDevice
    setup.standardOutput = output
    setup.standardError = output
    try setup.run()
    var said = Data()
    while case let more = output.fileHandleForReading.availableData, !more.isEmpty {
        said.append(more)
        let line = String(decoding: more, as: UTF8.self).split(whereSeparator: \.isNewline).last
        if let line { say(line.trimmingCharacters(in: .whitespaces)) }
    }
    setup.waitUntilExit()
    try? said.write(to: inHome("setup.log"))
    if setup.terminationStatus != 0 {
        let last = String(decoding: said, as: UTF8.self).split(whereSeparator: \.isNewline).suffix(6)
        throw SetupError(text: last.joined(separator: "\n"))
    }
    try Data(version.utf8).write(to: stamp)
}

/// The version that is set up, when it is this app's or a newer one that came in by itself (#336).
/// That replaces only the code: macOS guards the app in Applications, and would ask for Open Anyway again.
func isSetUp() -> Bool {
    guard let there = try? String(contentsOf: stamp, encoding: .utf8) else { return false }
    return there.compare(appVersion, options: .numeric) != .orderedAscending
}

func run(_ tool: String, _ arguments: [String]) throws {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: tool)
    process.arguments = arguments
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    try process.run()
    process.waitUntilExit()
    if process.terminationStatus != 0 {
        throw SetupError(text: "The new version couldn’t be opened (\(arguments[0]): \(process.terminationStatus)).")
    }
}

/// The code out of a newer Multi-MP3-mac.dmg, which src/updater.py fetched and checked. When it can't
/// be set up, the old code is back afterwards.
func takeOver(_ image: URL) throws {
    let volume = files.temporaryDirectory.appendingPathComponent("Multi-MP3-\(UUID().uuidString)")
    try run("/usr/bin/hdiutil", ["attach", image.path, "-nobrowse", "-readonly", "-mountpoint", volume.path])
    defer { try? run("/usr/bin/hdiutil", ["detach", volume.path, "-force"]) }
    let contents = volume.appendingPathComponent("\(name).app/Contents")
    let packed = contents.appendingPathComponent("Resources/app")
    guard let info = NSDictionary(contentsOf: contents.appendingPathComponent("Info.plist")),
          let version = info["CFBundleShortVersionString"] as? String else {
        throw SetupError(text: "The new version isn’t complete.")
    }
    let kept = inHome("update/before"), was = try? Data(contentsOf: stamp)
    try? files.removeItem(at: kept)
    try files.createDirectory(at: kept, withIntermediateDirectories: true)
    let items = try files.contentsOfDirectory(at: packed, includingPropertiesForKeys: nil).map(\.lastPathComponent)
    for item in items where files.fileExists(atPath: inHome(item).path) {
        try files.copyItem(at: inHome(item), to: kept.appendingPathComponent(item))
    }
    do {
        try setUp(from: packed, version: version, music: nil) { _ in }
    } catch {
        for item in items where files.fileExists(atPath: kept.appendingPathComponent(item).path) {
            try? files.removeItem(at: inHome(item))
            try? files.copyItem(at: kept.appendingPathComponent(item), to: inHome(item))
        }
        try? was?.write(to: stamp)
        throw error
    }
    try? files.removeItem(at: kept)
}

final class App: NSObject, NSApplicationDelegate, NSMenuDelegate, UNUserNotificationCenterDelegate {
    private var icon: NSStatusItem?
    private var login = NSMenuItem()
    private var window: NSWindow?
    private var progress = NSTextField(labelWithString: "")
    private var server: Process?
    private var serverInput = Pipe()       // closing it is what stops the server: see src/desktop.py
    private var said = Data()               // what the server printed, up to the end of a line
    private var stopping = false
    private var hidden = CommandLine.arguments.contains("--hidden")

    func applicationDidFinishLaunching(_ note: Notification) {
        let event = NSAppleEventManager.shared().currentAppleEvent
        if event?.eventID == kAEOpenApplication,
           event?.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem {
            hidden = true
        }
        // Docker's, or one from a terminal: a second one could only fail
        if answers() {
            if !hidden { openPage() }
            NSApp.terminate(nil)
            return
        }
        showIcon()
        let whole = [".venv/bin/python", ".venv-spotdl/bin/spotdl"].allSatisfy {
            files.isExecutableFile(atPath: inHome($0).path)
        }
        if isSetUp() && whole { startServer() } else { prepare() }
    }

    /// Opened again while it runs: only the page
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if server != nil { openPage() } else { window?.makeKeyAndOrderFront(nil) }
        return false
    }

    // ── The icon and its menu ───────────────────────────────────────

    private func showIcon() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "music.note.list", accessibilityDescription: name)
        item.button?.toolTip = name
        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = true
        add("Open \(name)", #selector(openPage), to: menu)
        add("Open the Songs’ Folder", #selector(openSongs), to: menu)
        add("Check for Updates…", #selector(checkForUpdates), to: menu)
        menu.addItem(.separator())
        login = add("Start When I Log In", #selector(switchLogin), to: menu)
        menu.addItem(.separator())
        add("Quit", #selector(quit), to: menu)
        item.menu = menu
        icon = item
    }

    @discardableResult
    private func add(_ title: String, _ action: Selector, to menu: NSMenu) -> NSMenuItem {
        let item = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
        item.target = self
        return item
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        login.state = SMAppService.mainApp.status == .enabled ? .on : .off
    }

    @objc private func openPage() { NSWorkspace.shared.open(page) }

    // The page asks GitHub, shows what is new and has the button that installs it
    @objc private func checkForUpdates() {
        if let updates = URL(string: "/?updates", relativeTo: page) { NSWorkspace.shared.open(updates.absoluteURL) }
    }

    @objc private func openSongs() {
        guard server != nil else { return }
        let open = Process()
        open.executableURL = inHome(".venv/bin/python")
        open.arguments = ["-m", "src.desktop", "--open-songs"]
        open.currentDirectoryURL = home
        try? open.run()
    }

    @objc private func switchLogin() {
        do {
            if SMAppService.mainApp.status == .enabled { try SMAppService.mainApp.unregister() }
            else { try SMAppService.mainApp.register() }
        } catch {
            ask("macOS didn’t allow that.", "Is \(name) in your Applications folder? Drag it there, open it from there and try again.\n\n\(error.localizedDescription)", ["OK"])
        }
    }

    @objc private func quit() {
        guard server != nil else { NSApp.terminate(nil); return }
        var request = URLRequest(url: page.appendingPathComponent("api/status"))
        request.timeoutInterval = 5
        URLSession.shared.dataTask(with: request) { data, _, _ in
            // With a login set it doesn't answer us, so then it asks every time
            let status = data.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
            let busy = status?["running"] as? Bool ?? true
            DispatchQueue.main.async {
                if busy && self.ask("Quit \(name)?", "A download that is running stops, and the next one goes on where it stopped.", ["Quit", "Cancel"]) != 0 { return }
                NSApp.terminate(nil)
            }
        }.resume()
    }

    /// Which button was pressed: 0 is the first
    @discardableResult
    private func ask(_ question: String, _ more: String, _ buttons: [String]) -> Int {
        let alert = NSAlert()
        alert.messageText = question
        alert.informativeText = more
        buttons.forEach { alert.addButton(withTitle: $0) }
        NSApp.activate(ignoringOtherApps: true)
        return alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
    }

    // ── The first start, and the first one of a new version ─────────

    private func prepare() {
        var music = argument(after: "--music")
        // An update: the settings are there, with the folder in them
        if music == nil && !files.fileExists(atPath: inHome(".env").path) {
            guard let chosen = chooseMusic() else { NSApp.terminate(nil); return }
            music = chosen
        }
        showProgress()
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                try setUp(music: music) { line in DispatchQueue.main.async { self.progress.stringValue = line } }
                DispatchQueue.main.async {
                    self.window?.close()
                    self.window = nil
                    self.startServer()
                }
            } catch {
                let why = (error as? SetupError)?.text ?? error.localizedDescription
                DispatchQueue.main.async { self.setUpFailed(why, music) }
            }
        }
    }

    private func setUpFailed(_ why: String, _ music: String?) {
        window?.close()
        window = nil
        if ask("\(name) isn’t complete yet.", "Something it needs could not be installed. Is the internet working?\n\n\(why)", ["Try Again", "Quit"]) == 0 {
            prepare()
        } else {
            NSApp.terminate(nil)
        }
    }

    private func chooseMusic() -> String? {
        // Not Documents, as on Windows: iCloud can have that one, and would upload every song
        let usual = files.homeDirectoryForCurrentUser.appendingPathComponent("Music/Multi-MP3").path
        while true {
            switch ask("Where should the music go?", "Each playlist gets a folder of its own in Multi-MP3, in your Music folder. Or choose another place.\n\nThen \(name) fetches what it needs: about half a gigabyte, which takes a few minutes.", ["Use the Music Folder", "Choose…", "Quit"]) {
            case 0: return usual
            case 1:
                let panel = NSOpenPanel()
                panel.canChooseFiles = false
                panel.canChooseDirectories = true
                panel.canCreateDirectories = true
                panel.prompt = "Use This Folder"
                panel.message = "The songs go in a folder called Multi-MP3 in here."
                if panel.runModal() == .OK, let url = panel.url {
                    return (url.lastPathComponent == name ? url : url.appendingPathComponent(name)).path
                }
            default: return nil
            }
        }
    }

    private func showProgress() {
        let title = NSTextField(labelWithString: "Getting Python, spotdl and ffmpeg. This takes a few minutes…")
        let bar = NSProgressIndicator()
        bar.isIndeterminate = true
        bar.startAnimation(nil)
        progress.stringValue = "Starting…"
        progress.textColor = .secondaryLabelColor
        progress.lineBreakMode = .byTruncatingTail
        progress.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let stack = NSStackView(views: [title, bar, progress])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.edgeInsets = NSEdgeInsets(top: 20, left: 20, bottom: 20, right: 20)
        let shown = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 460, height: 120), styleMask: [.titled, .miniaturizable],
                             backing: .buffered, defer: false)
        shown.isReleasedWhenClosed = false
        shown.title = name
        shown.contentView = stack
        NSLayoutConstraint.activate([
            stack.widthAnchor.constraint(equalToConstant: 460),
            bar.widthAnchor.constraint(equalToConstant: 420),
            progress.widthAnchor.constraint(equalToConstant: 420),
        ])
        shown.center()
        shown.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        window = shown
    }

    // ── The server ──────────────────────────────────────────────────

    private func startServer() {
        let process = Process()
        process.executableURL = inHome(".venv/bin/python")
        process.arguments = ["-m", "src.desktop", "--port", String(port), "--updates", "--notices"]
        process.currentDirectoryURL = home
        process.standardInput = serverInput
        let output = Pipe()
        output.fileHandleForReading.readabilityHandler = { from in
            let more = from.availableData
            if more.isEmpty { from.readabilityHandler = nil; return }       // it ended
            DispatchQueue.main.async { self.heard(more) }
        }
        process.standardOutput = output
        process.terminationHandler = { ended in
            let code = ended.terminationStatus
            DispatchQueue.main.async { self.serverEnded(code) }
        }
        do { try process.run() } catch {
            ask("\(name) couldn’t start.", error.localizedDescription, ["OK"])
            NSApp.terminate(nil)
            return
        }
        server = process
        if !hidden { openWhenItAnswers(tries: 240) }
    }

    /// A line of JSON is a message to show (src/desktop.py). A program it started can have printed something else
    private func heard(_ more: Data) {
        said.append(more)
        while let end = said.firstIndex(of: 10) {
            let line = Data(said[said.startIndex..<end])
            said = Data(said[said.index(after: end)...])
            if let notice = (try? JSONSerialization.jsonObject(with: line)) as? [String: String],
               let title = notice["title"], let text = notice["text"] {
                show(title, text)
            }
        }
    }

    private func show(_ title: String, _ text: String) {
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert]) { allowed, _ in      // macOS asks only the first time
            guard allowed else { return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = text
            center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .list])
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler done: @escaping () -> Void) {
        DispatchQueue.main.async { NSWorkspace.shared.open(URL(string: "/#system", relativeTo: page)!) }
        done()
    }

    private func openWhenItAnswers(tries: Int) {
        if answers() { openPage(); return }
        guard tries > 0, server != nil else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.openWhenItAnswers(tries: tries - 1) }
    }

    private func serverEnded(_ code: Int32) {
        server = nil
        if stopping { return }
        if code == 75 { update(); return }      // updater.EXIT_CODE
        ask("\(name) stopped by itself.", "The end of .web/server.log, in the songs’ folder, says why.", ["OK"])
        NSApp.terminate(nil)
    }

    /// The server fetched a newer version and made room for it. The page waits for it to answer again.
    private func update() {
        icon?.button?.toolTip = "\(name) is updating"
        icon?.button?.appearsDisabled = true
        DispatchQueue.global(qos: .userInitiated).async {
            do { try takeOver(inHome("update/Multi-MP3-mac.dmg")) } catch {
                let why = (error as? SetupError)?.text ?? error.localizedDescription
                try? Data(why.utf8).write(to: inHome("update/failed.txt"))
            }
            DispatchQueue.main.async {
                self.icon?.button?.toolTip = name
                self.icon?.button?.appearsDisabled = false
                self.serverInput = Pipe()       // the one before was the old server's
                self.hidden = true
                self.startServer()
            }
        }
    }

    /// Also when the Mac shuts down: a running download gets its Stop, and is waited for
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let server, server.isRunning, !stopping else { return .terminateNow }
        stopping = true
        icon?.button?.toolTip = "\(name) is stopping"
        icon?.button?.appearsDisabled = true
        try? serverInput.fileHandleForWriting.close()
        DispatchQueue.global().async {
            let deadline = Date().addingTimeInterval(90)
            while server.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.2) }
            if server.isRunning { kill(server.processIdentifier, SIGKILL) }
            DispatchQueue.main.async { sender.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
