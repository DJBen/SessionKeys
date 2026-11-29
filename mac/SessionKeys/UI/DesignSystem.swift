import AppKit
import SwiftUI

/// One small set of sizes, colours and controls used by every screen, so the
/// menu bar panel, the set-up window and Settings look like one app.
enum DS {
    enum Space {
        static let xs: CGFloat = 4
        static let s: CGFloat = 8
        static let m: CGFloat = 12
        static let l: CGFloat = 16
        static let xl: CGFloat = 24
        static let xxl: CGFloat = 36
    }

    enum Radius {
        static let control: CGFloat = 8
        static let card: CGFloat = 12
    }

    /// The same colours the pad's own screen uses for each state.
    enum Tone {
        static let work = Color(red: 0.16, green: 0.42, blue: 1.0)
        static let ask = Color(red: 0.96, green: 0.62, blue: 0.04)
        static let done = Color(red: 0.13, green: 0.72, blue: 0.36)
        static let trouble = Color(red: 0.92, green: 0.26, blue: 0.24)
        static let idle = Color(red: 0.56, green: 0.40, blue: 0.95)
        static let talk = Color(red: 0.93, green: 0.22, blue: 0.42)
        static let off = Color.secondary
    }

    static let accent = Tone.idle
}

extension PadStatus {
    var tone: Color {
        if talking { return DS.Tone.talk }
        if request { return DS.Tone.ask }
        switch state {
        case "running": return DS.Tone.work
        case "needs_input": return DS.Tone.ask
        case "stuck": return DS.Tone.trouble
        case "completed": return DS.Tone.done
        default: return DS.Tone.off
        }
    }
}

/// A rounded surface that groups related rows.
struct Card<Content: View>: View {
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: DS.Space.m) { content }
            .padding(DS.Space.l)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: DS.Radius.card))
    }
}

/// A coloured dot with one or two words: the only kind of status label.
struct StatusPill: View {
    var text: String
    var tone: Color
    var pulsing = false
    @State private var dim = false

    var body: some View {
        HStack(spacing: 6) {
            Circle()
                .fill(tone)
                .frame(width: 8, height: 8)
                .opacity(pulsing && dim ? 0.35 : 1)
                .animation(pulsing ? .easeInOut(duration: 0.9).repeatForever() : .default, value: dim)
            Text(text)
                .font(.callout.weight(.medium))
        }
        .onAppear { dim = true }
        .accessibilityElement(children: .combine)
    }
}

/// One line: a symbol, a title, and a control or mark at the end.
struct SettingRow<Trailing: View>: View {
    var symbol: String
    var title: String
    @ViewBuilder var trailing: Trailing

    var body: some View {
        HStack(spacing: DS.Space.m) {
            Image(systemName: symbol)
                .font(.body)
                .foregroundStyle(.secondary)
                .frame(width: 20)
            Text(title)
            Spacer(minLength: DS.Space.m)
            trailing
        }
        .frame(minHeight: 24)
    }
}

/// A green tick for "done", used wherever something has been granted.
struct DoneMark: View {
    var body: some View {
        Image(systemName: "checkmark.circle.fill")
            .foregroundStyle(DS.Tone.done)
            .accessibilityLabel("Done")
    }
}

struct PrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body.weight(.semibold))
            .foregroundStyle(.white)
            .padding(.horizontal, DS.Space.xl)
            .frame(height: 36)
            .background(DS.accent.opacity(enabled ? (configuration.isPressed ? 0.75 : 1) : 0.4),
                        in: RoundedRectangle(cornerRadius: DS.Radius.control))
    }
}

struct QuietButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body)
            .foregroundStyle(.secondary)
            .padding(.horizontal, DS.Space.m)
            .frame(height: 36)
            .opacity(configuration.isPressed ? 0.6 : 1)
            .contentShape(Rectangle())
    }
}

/// The pad itself, drawn small: two keys stacked beside a screen. Used as
/// the menu bar icon and inside the windows.
enum PadGlyph {
    enum Look: Hashable {
        case offline        // screen in outline
        case connected      // screen filled
        case needsYou       // screen filled, with a notch cut out
    }

    static func image(_ look: Look, height: CGFloat = 16) -> NSImage {
        let size = NSSize(width: height * 1.375, height: height)
        let image = NSImage(size: size, flipped: false) { rect in
            let unit = rect.height / 16
            let line = 1.5 * unit
            NSColor.black.set()
            // Two keys, stacked on the left.
            for y in [9.0, 2.0] {
                NSBezierPath(roundedRect: NSRect(x: 0.5 * unit, y: y * unit, width: 5 * unit, height: 5 * unit),
                             xRadius: 1.4 * unit, yRadius: 1.4 * unit).fill()
            }
            // The screen on the right.
            let screen = NSRect(x: 7.5 * unit, y: 2 * unit, width: 14 * unit, height: 12 * unit)
            let outline = NSBezierPath(roundedRect: screen.insetBy(dx: line / 2, dy: line / 2),
                                       xRadius: 2 * unit, yRadius: 2 * unit)
            switch look {
            case .offline:
                outline.lineWidth = line
                outline.stroke()
            case .connected:
                NSBezierPath(roundedRect: screen, xRadius: 2.4 * unit, yRadius: 2.4 * unit).fill()
            case .needsYou:
                let path = NSBezierPath(roundedRect: screen, xRadius: 2.4 * unit, yRadius: 2.4 * unit)
                path.appendOval(in: NSRect(x: screen.midX - 2.2 * unit, y: screen.midY - 2.2 * unit,
                                           width: 4.4 * unit, height: 4.4 * unit))
                path.windingRule = .evenOdd
                path.fill()
            }
            return true
        }
        image.isTemplate = true
        return image
    }
}

extension PadStatus {
    var glyph: PadGlyph.Look {
        if !connected { return .offline }
        return needsYou ? .needsYou : .connected
    }
}
