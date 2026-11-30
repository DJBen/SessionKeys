import AppKit
import SwiftUI

/// The program starts here. With a command-line flag it does one small job
/// and exits; otherwise it becomes the menu bar app.
@main
enum Main {
    static func main() {
        let arguments = CommandLine.arguments
        if arguments.contains("--permission-hook") {
            PermissionHook.run(arguments: arguments)
            exit(0)
        }
        if arguments.contains("--once") {
            // Print what would be sent to the pad right now, then exit.
            let now = Date().timeIntervalSince1970
            var page = 0
            if let index = arguments.firstIndex(of: "--page"), index + 1 < arguments.count {
                page = Int(arguments[index + 1]) ?? 0
            }
            let built = Sessions.build(Sessions.load(), now: now, page: page)
            let message: [String: Any] = ["v": built.view ?? NSNull(),
                                          "p": Spool.pendingRequest(now: now) ?? NSNull()]
            print(String(data: Sessions.json(message), encoding: .utf8) ?? "")
            exit(0)
        }
        if let index = arguments.firstIndex(of: "--snapshot"), index + 1 < arguments.count {
            MainActor.assumeIsolated { Snapshots.run(folder: arguments[index + 1]) }
            exit(0)
        }
        SessionKeysApp.main()
    }
}

struct SessionKeysApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var model = AppModel.shared

    var body: some Scene {
        MenuBarExtra {
            MenuPanel(model: model,
                      showSetup: { delegate.showSetup() },
                      showSettings: { delegate.showSettings() })
        } label: {
            Image(nsImage: PadGlyph.image(model.status.glyph))
                .accessibilityLabel("SessionKeys")
        }
        .menuBarExtraStyle(.window)
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var setupWindow: NSWindow?
    private var settingsWindow: NSWindow?
    private var updates: UpdateController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Under the unit tests the app is only a host: stay quiet.
        if ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] != nil { return }
        // Only one copy may talk to the pad.
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: Bundle.main.bundleIdentifier ?? "")
            .filter { $0 != .current }
        if let other = others.first {
            other.activate()
            NSApp.terminate(nil)
            return
        }
        AppModel.shared.start()
        updates = UpdateController()
        if !Preferences.onboarded { showSetup() }
    }

    func applicationWillTerminate(_ notification: Notification) {
        AppModel.shared.stop()
        FnKey.set(false)
        Spool.clearAlive()
    }

    func showSetup() {
        if setupWindow == nil {
            let view = Onboarding(model: AppModel.shared) { [weak self] in
                Preferences.onboarded = true
                self?.setupWindow?.close()
            }
            setupWindow = makeWindow(title: "Set Up SessionKeys", content: view, chrome: false)
        }
        present(setupWindow)
    }

    func showSettings() {
        if settingsWindow == nil {
            let view = SettingsView(model: AppModel.shared, updates: updates) { [weak self] in self?.showSetup() }
            settingsWindow = makeWindow(title: "SessionKeys Settings", content: view, chrome: true)
        }
        present(settingsWindow)
    }

    private func makeWindow<Content: View>(title: String, content: Content, chrome: Bool) -> NSWindow {
        let window = NSWindow(contentViewController: NSHostingController(rootView: content))
        window.title = title
        window.styleMask = chrome ? [.titled, .closable] : [.titled, .closable, .fullSizeContentView]
        window.titlebarAppearsTransparent = !chrome
        window.titleVisibility = chrome ? .visible : .hidden
        window.isMovableByWindowBackground = true
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.center()
        return window
    }

    private func present(_ window: NSWindow?) {
        NSApp.activate(ignoringOtherApps: true)
        window?.makeKeyAndOrderFront(nil)
    }

    func windowWillClose(_ notification: Notification) {
        guard let window = notification.object as? NSWindow else { return }
        if window === setupWindow {
            Preferences.onboarded = true        // closing set-up counts as "later"
            setupWindow = nil
        } else if window === settingsWindow {
            settingsWindow = nil
        }
    }
}
