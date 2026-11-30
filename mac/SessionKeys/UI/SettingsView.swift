import SwiftUI

/// Settings: four short groups, one line each.
struct SettingsView: View {
    @Bindable var model: AppModel
    var updates: UpdateController?
    var showSetup: () -> Void

    @State private var pairing: AppModel.Pairing?
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: DS.Space.l) {
            group("Pad") {
                SettingRow(symbol: "cable.connector", title: "Connection") {
                    Picker("Connection", selection: $model.linkMode) {
                        Text("Automatic").tag("auto")
                        Text("USB").tag("usb")
                        Text("Bluetooth").tag("ble")
                    }
                    .labelsHidden()
                    .fixedSize()
                }
                SettingRow(symbol: "key.fill", title: pairTitle) {
                    if model.padDrive {
                        Button(model.paired ? "Pair Again" : "Pair") { pairing = model.pair() }
                    } else if model.paired {
                        DoneMark()
                    }
                }
            }

            group("Permissions") {
                SettingRow(symbol: "hand.point.up.left.fill", title: "Accessibility") {
                    if model.accessibility {
                        DoneMark()
                    } else {
                        Button("Allow") { model.grantAccessibility() }
                    }
                }
                SettingRow(symbol: "dot.radiowaves.left.and.right", title: "Bluetooth") {
                    if model.bluetoothAllowed {
                        DoneMark()
                    } else {
                        Button("Allow") { model.askBluetooth() }
                    }
                }
            }

            group("General") {
                SettingRow(symbol: "power", title: "Open at login") {
                    Toggle("Open at login", isOn: Binding(get: { model.launchAtLogin },
                                                          set: { model.setLaunchAtLogin($0) }))
                        .labelsHidden()
                        .toggleStyle(.switch)
                }
                SettingRow(symbol: "speaker.wave.2.fill", title: "Sounds") {
                    Toggle("Sounds", isOn: $model.sounds)
                        .labelsHidden()
                        .toggleStyle(.switch)
                }
                SettingRow(symbol: "arrow.down.circle.fill", title: "Updates") {
                    Button("Check Now") { updates?.checkForUpdates() }
                        .disabled(updates?.canCheckForUpdates != true)
                        .help("SessionKeys also looks for a new version by itself, about once a day.")
                }
            }

            group("Approve from the Pad") {
                SettingRow(symbol: "checkmark.shield.fill", title: "Claude Code hook") {
                    Button(copied ? "Copied" : "Copy Settings") {
                        model.copyHookSnippet()
                        copied = true
                    }
                    .help("Paste into ~/.claude/settings.json. SessionKeys never edits that file.")
                }
            }

            HStack {
                Button("Run Set-Up Again", action: showSetup)
                Button("Show Log") { model.showLog() }
                Spacer()
                Text(version)
                    .foregroundStyle(.tertiary)
            }
            .buttonStyle(.link)
        }
        .padding(DS.Space.xl)
        .frame(width: 440)
    }

    private var pairTitle: String {
        switch pairing {
        case .written: return "Paired. Press reset on the pad"
        case .failed: return "Could not pair"
        case .noDrive: return "Plug the pad in to pair"
        default: return model.paired ? "Paired" : "Plug the pad in to pair"
        }
    }

    private var version: String {
        let short = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
        return "Version \(short)"
    }

    private func group<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: DS.Space.s) {
            Text(title)
                .font(.headline)
            Card { content() }
        }
    }
}
