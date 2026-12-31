import AppKit
import Foundation

// This menu bar launcher owns at most one loopback server. A server that was
// already running when we opened the app belongs to the other process.
@MainActor
final class ClarityLauncher: NSObject, NSApplicationDelegate {
    private let root = Bundle.main.bundleURL.deletingLastPathComponent()
    private let home = URL(string: "http://127.0.0.1:8765/")!
    private var item: NSStatusItem!
    private var titleItem: NSMenuItem!
    private var process: Process?
    private var starting = false
    private var closing = false
    private var failed = false
    private var logHandle: FileHandle?

    func applicationDidFinishLaunching(_ note: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let image = NSImage(systemSymbolName: "waveform", accessibilityDescription: "Clarity") {
            image.isTemplate = true
            item.button?.image = image
        } else {
            item.button?.title = "Clarity"
        }
        item.button?.toolTip = "Clarity"
        let menu = NSMenu()
        titleItem = menu.addItem(withTitle: "Clarity · Starting", action: nil, keyEquivalent: "")
        menu.addItem(.separator())
        for (title, action, key) in [
            ("Open Clarity", #selector(openPlayer), "o"),
            ("Lecture library", #selector(openLibrary), "l"),
            ("Show project folder", #selector(showFolder), "")
        ] {
            let entry = menu.addItem(withTitle: title, action: action, keyEquivalent: key)
            entry.target = self
        }
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Clarity", action: #selector(quitApp), keyEquivalent: "q").target = self
        item.menu = menu
        openPlayer()
    }

    private func health() async -> (ready: Bool, busy: Bool) {
        var request = URLRequest(url: home.appendingPathComponent("api/health"))
        request.timeoutInterval = 0.85
        request.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, response) = try? await URLSession.shared.data(for: request),
              (response as? HTTPURLResponse)?.statusCode == 200,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              json["app"] as? String == "clarity-lectures"
        else { return (false, false) }
        return (true, json["busy"] as? Bool ?? false)
    }

    private func launch() throws {
        let cache = root.appendingPathComponent(".clarity", isDirectory: true)
        try FileManager.default.createDirectory(at: cache, withIntermediateDirectories: true,
                                               attributes: [.posixPermissions: 0o700])
        let log = cache.appendingPathComponent("launcher.log")
        FileManager.default.createFile(atPath: log.path, contents: nil,
                                       attributes: [.posixPermissions: 0o600])
        logHandle = try FileHandle(forWritingTo: log)
        let child = Process()
        child.currentDirectoryURL = root
        child.executableURL = root.appendingPathComponent("scripts/run-server")
        var env = ProcessInfo.processInfo.environment
        env["CLARITY_PORT"] = "8765"
        child.environment = env
        child.standardOutput = logHandle
        child.standardError = logHandle
        child.terminationHandler = { [weak self] child in
            Task { @MainActor in
                guard let self, self.process === child else { return }
                self.process = nil
                try? self.logHandle?.close()
                if !self.closing {
                    self.titleItem.title = "Clarity · Stopped"
                    if self.starting { self.failed = true }
                }
            }
        }
        try child.run()
        process = child
    }

    private func show(_ url: URL) {
        guard !starting else { return }
        starting = true
        failed = false
        titleItem.title = "Clarity · Connecting"
        Task {
            defer { starting = false }
            if !(await health()).ready && process?.isRunning != true {
                do { try launch() } catch { failed = true }
            }
            for _ in 0..<320 {
                if (await health()).ready {
                    titleItem.title = "Clarity · On this Mac"
                    NSWorkspace.shared.open(url)
                    return
                }
                if failed { break }
                try? await Task.sleep(nanoseconds: 250_000_000)
            }
            titleItem.title = "Clarity · Stopped"
            let alert = NSAlert()
            alert.messageText = "Clarity couldn’t start"
            alert.informativeText = "Keep Clarity.app in the project folder with scripts and .venv. Check .clarity/launcher.log for details."
            alert.addButton(withTitle: "Show folder")
            alert.addButton(withTitle: "Close")
            NSApplication.shared.activate(ignoringOtherApps: true)
            if alert.runModal() == .alertFirstButtonReturn { showFolder() }
        }
    }

    @objc private func showFolder() { NSWorkspace.shared.open(root) }
    @objc private func openPlayer() { show(home) }
    @objc private func openLibrary() { show(URL(string: "#library", relativeTo: home)!.absoluteURL) }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        openPlayer()
        return true
    }
    @objc private func quitApp() {
        Task {
            let state = await health()
            if process != nil && state.busy {
                let alert = NSAlert()
                alert.messageText = "Clarity is preparing a lecture"
                alert.informativeText = "Quitting interrupts the current job. Completed steps will be available when you resume."
                alert.addButton(withTitle: "Keep working")
                alert.addButton(withTitle: "Quit")
                if alert.runModal() != .alertSecondButtonReturn { return }
            }
            NSApplication.shared.terminate(nil)
        }
    }

    func applicationWillTerminate(_ note: Notification) {
        closing = true
        if process?.isRunning == true { process?.terminate() }
    }
}

@main
@MainActor
struct Clarity {
    static func main() {
        let app = NSApplication.shared
        let launcher = ClarityLauncher()
        app.delegate = launcher
        app.setActivationPolicy(.accessory)
        withExtendedLifetime(launcher) { app.run() }
    }
}
