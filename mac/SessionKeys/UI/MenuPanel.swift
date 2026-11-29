import SwiftUI

/// The panel that drops from the menu bar icon.
struct MenuPanel: View {
    @Bindable var model: AppModel
    var showSetup: () -> Void
    var showSettings: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: DS.Space.m) {
            header
            session
            if model.oldHelper {
                notice("The older helper is running", action: "Stop It") { model.stopOldHelper() }
            } else if !model.accessibility {
                notice("Accessibility is off", action: "Allow") { model.grantAccessibility() }
            }
            Divider()
            footer
        }
        .padding(DS.Space.l)
        .frame(width: 300)
    }

    private var header: some View {
        HStack {
            Image(nsImage: PadGlyph.image(model.status.glyph, height: 18))
            Text("SessionKeys")
                .font(.headline)
            Spacer()
            StatusPill(text: model.status.linkWords,
                       tone: model.status.connected ? DS.Tone.done : DS.Tone.off,
                       pulsing: !model.status.connected)
        }
    }

    private var session: some View {
        Card {
            if model.status.title.isEmpty {
                Text("No session yet")
                    .foregroundStyle(.secondary)
            } else {
                StatusPill(text: model.status.request ? "Asking permission" : model.status.stateWords,
                           tone: model.status.tone,
                           pulsing: model.status.state == "running")
                Text(model.status.title)
                    .font(.title3.weight(.semibold))
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                Button(model.status.attention ? "Open the Session That Needs You" : "Open in Claude") {
                    model.openClaude()
                }
                .buttonStyle(.link)
            }
        }
    }

    private func notice(_ text: String, action: String, perform: @escaping () -> Void) -> some View {
        HStack {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(DS.Tone.ask)
            Text(text)
            Spacer()
            Button(action, action: perform)
        }
    }

    private var footer: some View {
        HStack {
            Button("Settings", action: showSettings)
            Button("Set-Up", action: showSetup)
            Spacer()
            Button("Quit") { NSApp.terminate(nil) }
        }
        .buttonStyle(.borderless)
    }
}
