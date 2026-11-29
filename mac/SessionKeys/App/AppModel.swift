import AppKit
import CoreBluetooth
import Observation
import Permiso
import ServiceManagement

/// Everything the windows and the menu bar show, in one place.
@MainActor
@Observable
final class AppModel {
    static let shared = AppModel()

    var status = PadStatus()
    var accessibility = FnKey.allowed
    var bluetooth = CBManager.authorization
    var paired = PadKey.load() != nil
    var padDrive = false                // the pad's USB drive is mounted
    var launchAtLogin = SMAppService.mainApp.status == .enabled
    var oldHelper = false               // the earlier Python helper is still running
    var linkMode = Preferences.linkMode {
        didSet { Preferences.linkMode = linkMode }
    }
    var sounds = Preferences.sounds {
        didSet { Preferences.sounds = sounds }
    }

    @ObservationIgnored private let engine = Engine()
    @ObservationIgnored private var timer: Timer?
    @ObservationIgnored private var probe: CBCentralManager?

    static let padVolume = "/Volumes/CIRCUITPY"
    static let oldHelperLabel = "com.sessionkeys.helper"

    private init() {
        engine.onStatus = { [weak self] status in
            self?.status = status
        }
    }

    // MARK: Lifecycle

    func start() {
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
        if !oldHelper { engine.start() }
    }

    func stop() {
        engine.stop()
    }

    private var ticks = 0

    private func refresh() {
        let allowed = FnKey.allowed
        if allowed != accessibility {
            accessibility = allowed
            if allowed { PermisoAssistant.shared.dismiss() }
        }
        let authorization = CBManager.authorization
        if authorization != bluetooth { bluetooth = authorization }
        let drive = FileManager.default.fileExists(atPath: Self.padVolume)
        if drive != padDrive { padDrive = drive }
        let hasKey = PadKey.load() != nil
        if hasKey != paired { paired = hasKey }
        if ticks % 5 == 0 { checkOldHelper() }
        ticks += 1
    }

    // MARK: Permissions

    /// Open System Settings with a helper that lets the user drag the app in.
    func grantAccessibility() {
        PermisoAssistant.shared.present(panel: .accessibility)
    }

    /// Have macOS show its Bluetooth question. It appears the first time a
    /// radio object is made, so make one.
    func askBluetooth() {
        BleTransport.mayAsk = true
        if bluetooth == .notDetermined {
            probe = CBCentralManager(delegate: nil, queue: nil)
        } else if bluetooth == .denied || bluetooth == .restricted {
            open("x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_Bluetooth")
        }
    }

    var bluetoothAllowed: Bool { bluetooth == .allowedAlways }

    // MARK: Pairing

    enum Pairing: Equatable {
        case noDrive
        case written
        case alreadyPaired
        case failed
    }

    /// Put this Mac's key in the pad's settings file, over USB.
    func pair() -> Pairing {
        let settings = Self.padVolume + "/settings.toml"
        guard FileManager.default.fileExists(atPath: Self.padVolume) else { return .noDrive }
        guard let key = PadKey.load(create: true).flatMap({ String(data: $0, encoding: .utf8) }) else {
            return .failed
        }
        let wanted = "SESSIONKEYS_BLE_KEY = \"\(key)\""
        let existing = (try? String(contentsOfFile: settings, encoding: .utf8)) ?? ""
        var lines = existing.components(separatedBy: "\n")
        if lines.last == "" { lines.removeLast() }
        if lines.contains(wanted) {
            paired = true
            return .alreadyPaired
        }
        if let index = lines.firstIndex(where: { $0.hasPrefix("SESSIONKEYS_BLE_KEY") }) {
            lines[index] = wanted
        } else {
            lines.append(wanted)
        }
        do {
            try (lines.joined(separator: "\n") + "\n").write(toFile: settings, atomically: false, encoding: .utf8)
        } catch {
            Log.write("pairing: could not write the pad's settings: \(error.localizedDescription)")
            return .failed
        }
        paired = true
        Log.write("pairing: the key was written to the pad")
        return .written
    }

    // MARK: Actions

    func open(_ url: String) {
        if let url = URL(string: url) { NSWorkspace.shared.open(url) }
    }

    func openClaude() {
        if status.attention {
            open("claude://code/needs-input")
        } else if !status.sessionID.isEmpty {
            open("claude://code/continue?session=\(status.sessionID)")
        } else {
            open("claude://code")
        }
    }

    func showLog() {
        NSWorkspace.shared.selectFile(Log.file, inFileViewerRootedAtPath: Log.folder)
    }

    func setLaunchAtLogin(_ on: Bool) {
        do {
            if on {
                try SMAppService.mainApp.register()
            } else {
                try SMAppService.mainApp.unregister()
            }
        } catch {
            Log.write("launch at login: \(error.localizedDescription)")
        }
        launchAtLogin = SMAppService.mainApp.status == .enabled
    }

    /// The settings a user adds to `~/.claude/settings.json` to approve
    /// requests from the pad. The app never edits that file itself.
    var hookSnippet: String {
        let path = Bundle.main.executablePath ?? "/Applications/SessionKeys.app/Contents/MacOS/SessionKeys"
        return """
        "hooks": {
          "PermissionRequest": [
            {
              "hooks": [
                {
                  "type": "command",
                  "command": "'\(path)' --permission-hook",
                  "timeout": 120
                }
              ]
            }
          ]
        }
        """
    }

    func copyHookSnippet() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(hookSnippet, forType: .string)
    }

    // MARK: The earlier Python helper

    private func launchctl(_ arguments: [String]) -> Int32 {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        process.arguments = arguments
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            process.waitUntilExit()
            return process.terminationStatus
        } catch {
            return -1
        }
    }

    private func checkOldHelper() {
        let running = launchctl(["print", "gui/\(getuid())/\(Self.oldHelperLabel)"]) == 0
        if running != oldHelper {
            oldHelper = running
            if running {
                engine.stop()           // two programs must not talk to one pad
            } else {
                engine.start()
            }
        }
    }

    /// Stop the Python helper for this login session. Its start-up file is
    /// left in place; removing it is the user's call.
    func stopOldHelper() {
        _ = launchctl(["bootout", "gui/\(getuid())/\(Self.oldHelperLabel)"])
        checkOldHelper()
    }
}

extension PadStatus {
    /// One or two plain words for the session's state.
    var stateWords: String {
        switch state {
        case "running": return phase.isEmpty ? "Running" : phase
        case "needs_input": return "Needs you"
        case "stuck": return "Stuck"
        case "completed": return "Done"
        case "stopped": return "Stopped"
        default: return "No session"
        }
    }

    var linkWords: String {
        switch link {
        case .usb: return "USB"
        case .bluetooth: return "Bluetooth"
        case .searching: return "Searching"
        }
    }

    var connected: Bool { link != .searching }
    var needsYou: Bool { request || state == "needs_input" || attention }
}
