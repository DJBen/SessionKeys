import AppKit
import SwiftUI

/// Draws every screen of the app to PNG files, without the pad and without
/// touching any permission. For checking the design:
///
///     SessionKeys.app/Contents/MacOS/SessionKeys --snapshot <folder>
@MainActor
enum Snapshots {
    static func run(folder: String) {
        _ = NSApplication.shared
        try? FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
        let model = AppModel.shared

        var running = PadStatus()
        running.link = .bluetooth
        running.title = "Add dark mode to the settings page"
        running.state = "running"
        running.phase = "Editing files"

        var asking = running
        asking.link = .usb
        asking.state = "needs_input"

        for dark in [false, true] {
            let suffix = dark ? "-dark" : ""
            model.status = running
            model.accessibility = true
            shot(MenuPanel(model: model, showSetup: {}, showSettings: {}), "menu-running" + suffix, folder, dark)
            model.status = asking
            shot(MenuPanel(model: model, showSetup: {}, showSettings: {}), "menu-needs-you" + suffix, folder, dark)
            model.status = PadStatus()
            model.accessibility = false
            shot(MenuPanel(model: model, showSetup: {}, showSettings: {}), "menu-searching" + suffix, folder, dark)

            model.accessibility = false
            for step in Onboarding.Step.allCases {
                model.status = step == .done ? running : PadStatus()
                shot(Onboarding(model: model, start: step, finish: {}), "setup-\(step.rawValue)-\(step)" + suffix,
                     folder, dark)
            }
            model.accessibility = true
            model.status = running
            shot(SettingsView(model: model, showSetup: {}), "settings" + suffix, folder, dark)
        }

        let glyphs = HStack(spacing: 24) {
            ForEach([PadGlyph.Look.offline, .connected, .needsYou], id: \.self) { look in
                Image(nsImage: PadGlyph.image(look, height: 64))
            }
        }
        .padding(24)
        shot(glyphs, "menu-bar-icons", folder, false)
        shot(glyphs, "menu-bar-icons-dark", folder, true)
    }

    private static func shot<Content: View>(_ view: Content, _ name: String, _ folder: String, _ dark: Bool) {
        let host = NSHostingView(rootView: view.background(Color(nsColor: .windowBackgroundColor)))
        host.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        host.frame = NSRect(origin: .zero, size: host.fittingSize)
        let window = NSWindow(contentRect: host.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.appearance = host.appearance
        window.contentView = host
        host.layoutSubtreeIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.4))
        guard let bitmap = host.bitmapImageRepForCachingDisplay(in: host.bounds) else { return }
        host.cacheDisplay(in: host.bounds, to: bitmap)
        try? bitmap.representation(using: .png, properties: [:])?
            .write(to: URL(fileURLWithPath: folder + "/" + name + ".png"))
    }
}
