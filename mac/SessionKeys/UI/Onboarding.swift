import SwiftUI

/// First-run set-up: one thing per page, one button per page.
struct Onboarding: View {
    @Bindable var model: AppModel
    var finish: () -> Void

    enum Step: Int, CaseIterable {
        case welcome, accessibility, bluetooth, pair, done
    }

    @State private var step: Step
    @State private var pairing: AppModel.Pairing?

    init(model: AppModel, start: Step = .welcome, finish: @escaping () -> Void) {
        self.model = model
        self.finish = finish
        _step = State(initialValue: start)
    }

    var body: some View {
        VStack(spacing: 0) {
            page
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .padding(.horizontal, DS.Space.xxl)
                .id(step)
                .transition(.opacity)
            HStack(spacing: DS.Space.s) {
                ForEach(Step.allCases, id: \.self) { item in
                    Capsule()
                        .fill(item == step ? DS.accent : Color.secondary.opacity(0.3))
                        .frame(width: item == step ? 18 : 6, height: 6)
                }
            }
            .padding(.bottom, DS.Space.xl)
            .accessibilityHidden(true)
        }
        .frame(width: 480, height: 520)
        .animation(.easeInOut(duration: 0.2), value: step)
        .onChange(of: model.accessibility) { _, granted in
            if granted && step == .accessibility { next() }
        }
        .onChange(of: model.bluetooth) { _, _ in
            if model.bluetoothAllowed && step == .bluetooth { next() }
        }
    }

    private func next() {
        if let following = Step(rawValue: step.rawValue + 1) { step = following }
    }

    @ViewBuilder private var page: some View {
        switch step {
        case .welcome:
            Page(title: "SessionKeys",
                 line: "Your Claude Code session, on a pad beside your keyboard.") {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable()
                    .frame(width: 128, height: 128)
            } actions: {
                Button("Get Started", action: next)
                    .buttonStyle(PrimaryButtonStyle())
                    .keyboardShortcut(.defaultAction)
            }

        case .accessibility:
            Page(title: "Allow Accessibility",
                 line: "The talk key presses Fn for you, and the pad shows what is in Claude's prompt box.") {
                Symbol(name: "hand.point.up.left.fill", done: model.accessibility)
            } actions: {
                if model.accessibility {
                    Button("Continue", action: next)
                        .buttonStyle(PrimaryButtonStyle())
                        .keyboardShortcut(.defaultAction)
                } else {
                    Button("Open Settings") { model.grantAccessibility() }
                        .buttonStyle(PrimaryButtonStyle())
                        .keyboardShortcut(.defaultAction)
                    Button("Later", action: next)
                        .buttonStyle(QuietButtonStyle())
                }
            }

        case .bluetooth:
            Page(title: "Allow Bluetooth",
                 line: "Use the pad on its battery, with no cable.") {
                Symbol(name: "dot.radiowaves.left.and.right", done: model.bluetoothAllowed)
            } actions: {
                if model.bluetoothAllowed {
                    Button("Continue", action: next)
                        .buttonStyle(PrimaryButtonStyle())
                        .keyboardShortcut(.defaultAction)
                } else {
                    Button("Allow Bluetooth") { model.askBluetooth() }
                        .buttonStyle(PrimaryButtonStyle())
                        .keyboardShortcut(.defaultAction)
                    Button("USB Only") {
                        step = .done
                    }
                    .buttonStyle(QuietButtonStyle())
                }
            }

        case .pair:
            Page(title: pairTitle, line: pairLine) {
                Symbol(name: "cable.connector", done: model.paired && pairing != .failed)
            } actions: {
                if pairing == .written || pairing == .alreadyPaired || (model.paired && !model.padDrive) {
                    Button("Continue", action: next)
                        .buttonStyle(PrimaryButtonStyle())
                        .keyboardShortcut(.defaultAction)
                } else {
                    Button("Pair") { pairing = model.pair() }
                        .buttonStyle(PrimaryButtonStyle())
                        .keyboardShortcut(.defaultAction)
                        .disabled(!model.padDrive)
                    Button("Later", action: next)
                        .buttonStyle(QuietButtonStyle())
                }
            }

        case .done:
            Page(title: model.status.connected ? "Pad Connected" : "Ready",
                 line: "SessionKeys lives in the menu bar.") {
                Image(nsImage: PadGlyph.image(model.status.glyph, height: 72))
                    .foregroundStyle(model.status.connected ? DS.Tone.done : .secondary)
            } actions: {
                Toggle("Open at login", isOn: Binding(get: { model.launchAtLogin },
                                                      set: { model.setLaunchAtLogin($0) }))
                    .toggleStyle(.switch)
                    .padding(.bottom, DS.Space.s)
                Button("Done", action: finish)
                    .buttonStyle(PrimaryButtonStyle())
                    .keyboardShortcut(.defaultAction)
            }
        }
    }

    private var pairTitle: String {
        switch pairing {
        case .written: return "Press Reset on the Pad"
        case .alreadyPaired: return "Already Paired"
        case .failed: return "Could Not Pair"
        default: return model.paired && !model.padDrive ? "Already Paired" : "Pair the Pad"
        }
    }

    private var pairLine: String {
        switch pairing {
        case .written: return "The pad now holds this Mac's key. One press of its reset button switches Bluetooth on."
        case .alreadyPaired: return "The pad already holds this Mac's key."
        case .failed: return "The pad's settings file could not be changed. Unplug it, plug it back in and try again."
        default:
            if model.paired && !model.padDrive { return "This Mac already has a key for the pad." }
            return model.padDrive ? "The pad is plugged in." : "Plug the pad in with its USB cable."
        }
    }
}

/// The shape every set-up page shares: a picture, a title, one line, buttons.
private struct Page<Art: View, Actions: View>: View {
    var title: String
    var line: String
    @ViewBuilder var art: Art
    @ViewBuilder var actions: Actions

    var body: some View {
        VStack(spacing: DS.Space.l) {
            Spacer()
            art
                .frame(height: 140)
            Text(title)
                .font(.largeTitle.weight(.bold))
                .multilineTextAlignment(.center)
            Text(line)
                .font(.title3)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            Spacer()
            VStack(spacing: DS.Space.xs) { actions }
                .frame(minHeight: 84, alignment: .top)
        }
    }
}

/// A large symbol in a tinted circle, with a tick once the step is done.
private struct Symbol: View {
    var name: String
    var done: Bool

    var body: some View {
        ZStack(alignment: .bottomTrailing) {
            Image(systemName: name)
                .font(.system(size: 48, weight: .medium))
                .foregroundStyle(DS.accent)
                .frame(width: 120, height: 120)
                .background(DS.accent.opacity(0.14), in: Circle())
            if done {
                Image(systemName: "checkmark.circle.fill")
                    .font(.system(size: 32))
                    .foregroundStyle(.white, DS.Tone.done)
                    .transition(.scale.combined(with: .opacity))
            }
        }
        .animation(.spring(duration: 0.3), value: done)
    }
}
