import AppKit
import ApplicationServices

/// Presses and releases the Mac's Fn (Globe) key in software.
///
/// A USB keyboard cannot send Fn: it is not part of the standard keyboard
/// protocol. So the pad tells the app when the talk key goes down and up, and
/// the app posts the same event the built-in keyboard would. macOS only
/// allows that for apps enabled under Privacy & Security > Accessibility.
enum FnKey {
    private static let keycode: CGKeyCode = 63          // kVK_Function
    private static let baseFlags: UInt64 = 0x100

    static var allowed: Bool { AXIsProcessTrusted() }

    static func set(_ down: Bool) {
        guard let event = CGEvent(keyboardEventSource: nil, virtualKey: keycode, keyDown: down) else { return }
        event.type = .flagsChanged
        event.flags = CGEventFlags(rawValue: baseFlags | (down ? CGEventFlags.maskSecondaryFn.rawValue : 0))
        event.post(tap: .cghidEventTap)
    }
}

/// Reads and acts on the prompt box of the Claude app while it is in front.
///
/// Uses macOS accessibility. It looks only at the control that has focus, and
/// only when that is Claude's prompt box. The start of the text in the box is
/// shown on the pad (hidden from other radios over Bluetooth); it is never
/// written to the log or to disk.
final class ClaudeWindow {
    static let bundle = "com.anthropic.claudefordesktop"
    static let returnKey: CGKeyCode = 36
    static let escapeKey: CGKeyCode = 53
    static let deleteKey: CGKeyCode = 51
    static let aKey: CGKeyCode = 0

    /// Labels the app will never press as a button, whatever a session
    /// offers: permission decisions stay on the pad's own APPROVE / DENY flow.
    static let neverPress: Set<String> = ["allow", "allow once", "always allow", "allow for this session",
                                          "approve", "deny", "yes", "ok"]

    private var enabledPID: pid_t = 0

    /// The Claude app's process id if it is the frontmost app, else nil.
    func frontPID() -> pid_t? {
        guard let app = NSWorkspace.shared.frontmostApplication,
              app.bundleIdentifier == Self.bundle else { return nil }
        return app.processIdentifier
    }

    private func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
        var value: CFTypeRef?
        return AXUIElementCopyAttributeValue(element, name as CFString, &value) == .success ? value : nil
    }

    private func text(_ element: AXUIElement, _ name: String) -> String? {
        attribute(element, name) as? String
    }

    private func element(_ element: AXUIElement, _ name: String) -> AXUIElement? {
        guard let value = attribute(element, name), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        return (value as! AXUIElement)
    }

    private func isPrompt(_ element: AXUIElement) -> Bool {
        text(element, kAXRoleAttribute) == "AXTextArea" && text(element, kAXDescriptionAttribute) == "Prompt"
    }

    private func application(_ pid: pid_t) -> AXUIElement {
        let app = AXUIElementCreateApplication(pid)
        if pid != enabledPID {
            // Ask the app to expose its controls to accessibility tools.
            AXUIElementSetAttributeValue(app, "AXManualAccessibility" as CFString, kCFBooleanTrue)
            enabledPID = pid
            Thread.sleep(forTimeInterval: 0.3)
        }
        return app
    }

    /// (text, hint) of Claude's prompt box if Claude is in front and the box
    /// has the keyboard; otherwise nil.
    func prompt() -> (text: String, hint: String)? {
        guard FnKey.allowed, let pid = frontPID() else { return nil }
        let app = application(pid)
        guard let focused = element(app, kAXFocusedUIElementAttribute), isPrompt(focused) else { return nil }
        return ((text(focused, kAXValueAttribute) ?? "").trimmingCharacters(in: .whitespacesAndNewlines),
                text(focused, kAXPlaceholderValueAttribute) ?? "")
    }

    /// True when Claude is in front and its focused prompt box has text.
    var promptWaiting: Bool { !(prompt()?.text.isEmpty ?? true) }

    /// True when Claude is in front with its prompt box focused (empty or not).
    var promptFocused: Bool { prompt() != nil }

    /// Walk the controls of Claude's front window, newest call first out.
    private func search(_ pid: pid_t, visit: (AXUIElement) -> Bool) {
        let app = application(pid)
        var stack: [AXUIElement] = [element(app, kAXFocusedWindowAttribute) ?? app]
        var visited = 0
        let deadline = Date().addingTimeInterval(2)
        while let item = stack.popLast(), visited < 8000, Date() < deadline {
            visited += 1
            if visit(item) { return }
            if let children = attribute(item, kAXChildrenAttribute) as? [AXUIElement] {
                stack.append(contentsOf: children.reversed())
            }
        }
    }

    /// Press the button with this label in Claude's front window. Used for
    /// the answer buttons the app shows at the end of a turn.
    func pressButton(_ label: String) -> Bool {
        let wanted = label.lowercased()
        guard FnKey.allowed, !Self.neverPress.contains(wanted), let pid = frontPID() else { return false }
        var match: AXUIElement?
        search(pid) { item in
            if self.text(item, kAXRoleAttribute) == "AXButton" {
                let name = self.text(item, kAXTitleAttribute).flatMap { $0.isEmpty ? nil : $0 }
                    ?? self.text(item, kAXDescriptionAttribute) ?? ""
                if Sessions.clip(Sessions.asciiOnly(name), 24).lowercased() == wanted {
                    match = item            // keep the last one: the newest turn
                }
            }
            return false
        }
        guard let match else { return false }
        return AXUIElementPerformAction(match, kAXPressAction as CFString) == .success
    }

    /// Put the keyboard in Claude's prompt box, once Claude is in front.
    ///
    /// Called after Claude was asked to come forward, so that talking or
    /// typing straight away lands in the box. Only focus moves: nothing is
    /// typed or sent.
    func focusPrompt(wait: Double = 3) -> Bool {
        guard FnKey.allowed else { return false }
        let deadline = Date().addingTimeInterval(wait)
        var pid = frontPID()
        while pid == nil && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.1)
            pid = frontPID()
        }
        guard let pid else { return false }
        Thread.sleep(forTimeInterval: 0.4)          // let the session's page settle
        if prompt() != nil { return true }
        var found = false
        search(pid) { item in
            guard self.isPrompt(item) else { return false }
            AXUIElementSetAttributeValue(item, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            found = true
            return true
        }
        guard found else { return false }
        Thread.sleep(forTimeInterval: 0.15)
        return prompt() != nil
    }

    /// Type text as if from the keyboard, a few characters per event.
    func type(_ text: String) {
        let units = Array(text.utf16)
        var start = 0
        while start < units.count {
            let chunk = Array(units[start..<min(start + 16, units.count)])
            for down in [true, false] {
                if let event = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down) {
                    event.keyboardSetUnicodeString(stringLength: chunk.count, unicodeString: chunk)
                    event.post(tap: .cghidEventTap)
                }
            }
            Thread.sleep(forTimeInterval: 0.02)
            start += 16
        }
    }

    func press(_ key: CGKeyCode, flags: CGEventFlags = []) {
        for down in [true, false] {
            if let event = CGEvent(keyboardEventSource: nil, virtualKey: key, keyDown: down) {
                if !flags.isEmpty { event.flags = flags }
                event.post(tap: .cghidEventTap)
            }
            Thread.sleep(forTimeInterval: 0.02)
        }
    }
}
