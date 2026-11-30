import AppKit
import Foundation

/// What the engine last knew, for the menu bar and the windows to show.
struct PadStatus: Equatable {
    enum Link: Equatable {
        case searching
        case usb
        case bluetooth
    }
    var link: Link = .searching
    var title = ""                  // the session you are in
    var sessionID = ""
    var state = ""                  // running, needs_input, stuck, completed, stopped
    var phase = ""                  // a few words while running
    var attention = false           // another session needs you
    var request = false             // a permission request is on the pad
    var talking = false             // the talk key is held
}

/// Notices when the current session finishes a long turn or starts waiting.
private struct Watcher {
    static let longTurn = 30.0      // seconds a turn must run before its finish is announced
    var session: String?
    var status: String?
    var runningSince: Double?

    mutating func effect(current: Sessions.Session?, view: [String: Any]?, now: Double) -> String? {
        guard let current, let view, let id = current["sessionId"] as? String,
              let status = view["st"] as? String else { return nil }
        let wasRunning = self.status == "running" || self.status == "stuck"
        let isRunning = status == "running" || status == "stuck"
        var result: String?
        if id == session && status != self.status {
            let ran = runningSince.map { now - $0 } ?? 0
            if status == "completed" && wasRunning && ran >= Self.longTurn {
                result = "done"
            } else if status == "needs_input" {
                result = "needs"
            }
        }
        if id != session || status != self.status {
            if isRunning {
                if id != session || !wasRunning { runningSince = now }
            } else {
                runningSince = nil
            }
        }
        session = id
        self.status = status
        return result
    }
}

/// The loop that keeps the pad up to date and carries out what it asks.
/// A port of `run()` and `handle_line()` in `host/sessionkeys.py`.
final class Engine {
    static let sendAfterTalk = 6.0      // seconds a send pressed after dictating stays wanted
    static let draftCharacters = 186    // how much of the prompt box the pad shows: five lines

    /// Called on the main thread whenever the status changes.
    var onStatus: ((PadStatus) -> Void)?

    private let claude = ClaudeWindow()
    private var thread: Thread?
    private let lock = NSLock()
    private var wanted = false
    private var status = PadStatus()
    private var lastTalkUp = 0.0
    private var sendWhenTextUntil = 0.0
    private var watcher = Watcher()

    var running: Bool {
        lock.lock()
        defer { lock.unlock() }
        return wanted
    }

    func start() {
        lock.lock()
        defer { lock.unlock() }
        guard !wanted else { return }
        wanted = true
        let thread = Thread { [weak self] in self?.run() }
        thread.name = "SessionKeys engine"
        thread.qualityOfService = .userInitiated
        self.thread = thread
        thread.start()
    }

    func stop() {
        lock.lock()
        wanted = false
        lock.unlock()
    }

    // MARK: Helpers

    private func publish(_ change: (inout PadStatus) -> Void) {
        var next = status
        change(&next)
        guard next != status else { return }
        status = next
        DispatchQueue.main.async { self.onStatus?(next) }
    }

    private func open(_ url: String) {
        guard let url = URL(string: url) else { return }
        DispatchQueue.main.async { NSWorkspace.shared.open(url) }
    }

    private func play(_ sound: String) {
        guard Preferences.sounds else { return }
        DispatchQueue.main.async { NSSound(named: sound)?.play() }
    }

    /// After a jump: put the keyboard in Claude's prompt box, without holding
    /// up the pad (the talk key may be pressed straight after the jump key).
    private func focusPromptSoon() {
        DispatchQueue.global(qos: .userInitiated).async {
            if !ClaudeWindow().focusPrompt() {
                Log.write("jump: could not put the keyboard in Claude's prompt box")
            }
        }
    }

    /// What is typed or dictated in Claude's prompt box, for the pad to show.
    private func readDraft() -> (shown: String, words: Int)? {
        guard let found = claude.prompt(), !found.text.isEmpty else { return nil }
        let words = found.text.split(whereSeparator: \.isWhitespace).count
        var shown = Sessions.asciiOnly(found.text)
        if shown.isEmpty { shown = "(nothing this screen can show)" }
        if shown.count > Self.draftCharacters {
            shown = String(shown.prefix(Self.draftCharacters))
            while shown.last == " " { shown.removeLast() }
            shown += " ..."
        }
        return (shown, words)
    }

    /// Carry out a send that was pressed before the dictated words arrived.
    private func sendDictationWhenReady(hasDraft: Bool, now: Double) {
        guard sendWhenTextUntil > 0 else { return }
        if hasDraft {
            sendWhenTextUntil = 0
            Thread.sleep(forTimeInterval: 0.25)         // let the dictation app finish typing
            if claude.promptWaiting {
                Log.write("the dictated words arrived -> submit")
                claude.press(ClaudeWindow.returnKey)
            }
        } else if now > sendWhenTextUntil {
            sendWhenTextUntil = 0
            Log.write("no dictated words arrived; nothing sent")
        }
    }

    // MARK: What the pad asks for

    private func handle(_ line: String, built: Sessions.Built, send: ([String: Any]) -> Void) {
        let view = built.view
        let current = built.current
        let sessionID = current?["sessionId"] as? String
        let rest = String(line.dropFirst(2))

        if line.hasPrefix("E ") {                           // the pad restarted after an error
            Log.write("the pad restarted itself after an error: " + rest)
        } else if line.hasPrefix("Q "), let index = Int(rest) {     // a row on the queue page
            if index >= 0, index < built.queue.count, let id = built.queue[index]["sessionId"] as? String {
                Log.write("queue -> \(Sessions.asciiOnly(built.queue[index]["title"]))")
                open("claude://code/continue?session=\(id)")
            }
        } else if line.hasPrefix("R "), let index = Int(rest), let sessionID {      // a quick reply
            let replies = view?["qr"] as? [String] ?? []
            guard index >= 0, index < replies.count else { return }
            open("claude://code/continue?session=\(sessionID)")
            Thread.sleep(forTimeInterval: 0.8)              // let the app come forward first
            if claude.pressButton(replies[index]) {
                // The app's own answer button: works even with a draft in the
                // prompt box, and leaves that draft alone.
                Log.write("answer button pressed: " + replies[index])
            } else if !claude.promptFocused {
                Log.write("quick reply not sent: Claude's prompt box is not focused")
                send(["fx": "fail"])
            } else if claude.promptWaiting {
                // Never add to, or send, something already typed in the box.
                Log.write("quick reply not sent: the prompt box already has text")
                send(["fx": "fail"])
            } else {
                Log.write("quick reply sent: " + replies[index])
                claude.type(replies[index])
                Thread.sleep(forTimeInterval: 0.15)
                claude.press(ClaudeWindow.returnKey)
            }
        } else if line == "S", let sessionID {              // STOP button on the touchscreen
            Log.write("stop -> \(Sessions.asciiOnly(current?["title"]))")
            open("claude://code/continue?session=\(sessionID)")
            Thread.sleep(forTimeInterval: 0.8)              // let the app come forward first
            claude.press(ClaudeWindow.escapeKey)
        } else if (line == "J" || line == "X") && claude.promptWaiting {
            // Claude is already in front with a prompt typed or dictated: send it.
            Log.write(line == "J" ? "jump key -> submit the waiting prompt"
                      : "SEND on the pad -> submit the waiting prompt")
            claude.press(ClaudeWindow.returnKey)
        } else if line == "C" && claude.promptWaiting {
            // CLEAR on the pad: select everything in the prompt box and delete it.
            Log.write("CLEAR on the pad -> empty the prompt box")
            claude.press(ClaudeWindow.aKey, flags: .maskCommand)
            claude.press(ClaudeWindow.deleteKey)
        } else if line == "J" && Date().timeIntervalSince1970 - lastTalkUp < Self.sendAfterTalk
                    && claude.promptFocused {
            // Pressed right after dictating, before the words have landed in
            // the box: remember it, and send as soon as they do.
            sendWhenTextUntil = Date().timeIntervalSince1970 + Self.sendAfterTalk
            Log.write("jump key -> will submit when the dictated words arrive")
        } else if line == "X" || line == "C" {              // the box emptied or lost focus meanwhile
            Log.write("pad asked to \(line == "X" ? "send" : "clear") but the prompt box is not in use")
        } else if line == "J" || line == "T" {              // jump key, or a tap on the preview
            if Sessions.truthy(view?["attn"]) {
                Log.write("jump -> a session that needs you")
                open("claude://code/needs-input")
                focusPromptSoon()
            } else if let sessionID {
                Log.write("jump -> \(Sessions.asciiOnly(current?["title"]))")
                open("claude://code/continue?session=\(sessionID)")
                focusPromptSoon()
            }
        } else if line.hasPrefix("A ") || line.hasPrefix("D ") {    // approve / deny from the touchscreen
            let allow = line.hasPrefix("A ")
            Log.write("pad \(allow ? "APPROVED" : "DENIED") request \(rest)")
            Spool.answer(rest.trimmingCharacters(in: .whitespaces), ["allow": allow])
        } else if line.hasPrefix("O ") {                    // an answer button on the touchscreen
            let parts = line.split(separator: " ").map(String.init)
            if parts.count == 3, let option = Int(parts[2]), option >= 0 {
                Log.write("pad answered request \(parts[1]) with option \(option + 1)")
                Spool.answer(parts[1], ["option": option])
            }
        } else if line == "PTT1" || line == "PTT0" {        // talk key down / up -> Fn down / up
            let down = line == "PTT1"
            FnKey.set(down)
            publish { $0.talking = down }
            if down && !FnKey.allowed {
                Log.write("talk key pressed, but SessionKeys is not allowed to press Fn yet: "
                          + "enable it under Privacy & Security > Accessibility")
            } else if down {
                Log.write("talk key down -> Fn")
            } else {
                lastTalkUp = Date().timeIntervalSince1970
                Log.write("talk key up")
            }
        }
    }

    // MARK: The loop

    private func makeTransport() -> Transport {
        let ble = BleTransport { Log.write($0) }
        switch Preferences.linkMode {
        case "usb": return UsbTransport()
        case "ble": return ble
        default: return AutoTransport(usb: UsbTransport(), ble: ble)
        }
    }

    private func summarise(_ built: Sessions.Built, request: Bool) {
        let view = built.view
        publish {
            $0.title = view?["t"] as? String ?? ""
            $0.sessionID = built.current?["sessionId"] as? String ?? ""
            $0.state = view?["st"] as? String ?? ""
            $0.phase = view?["ph"] as? String ?? ""
            $0.attention = Sessions.truthy(view?["attn"])
            $0.request = request
        }
    }

    private func run() {
        var mode = Preferences.linkMode
        var link = makeTransport()
        var linkUp = false
        var searchLogged = false
        var lastSent: Data?
        var lastSendTime = 0.0
        var lastHeard = Date().timeIntervalSince1970
        var talkHeld = false
        var padPage = 0
        var readTop = 0                             // the READ page: first line wanted,
        var readKey = 0                             // and the answer it belongs to
        Log.write("allowed to press Fn: \(FnKey.allowed) - link: \(mode)")
        FnKey.set(false)                            // start from a known released state

        func shut(_ link: Transport) {
            link.close()
            (link as? AutoTransport)?.shutDown()
            (link as? BleTransport)?.stop()
        }

        // One pass of the loop. Each pass gets its own autorelease pool: the
        // session files are re-read twice a second, and without a pool on
        // this thread nothing read would ever be freed.
        func pass() {
            if Preferences.linkMode != mode {       // changed in Settings
                shut(link)
                mode = Preferences.linkMode
                link = makeTransport()
                linkUp = false
                Log.write("link: \(mode)")
            }
            let now = Date().timeIntervalSince1970
            Spool.touchAlive()
            let built = Sessions.build(Sessions.load(), now: now, page: padPage,
                                       readTop: readTop, readKey: readKey)
            let request = Spool.pendingRequest(now: now)
            summarise(built, request: request != nil)

            if !linkUp {
                publish {
                    $0.link = .searching
                    $0.talking = false
                }
                do {
                    guard let place = try link.open() else {
                        if link.announceSearch || !searchLogged { Log.write("pad not found, retrying") }
                        searchLogged = true
                        Thread.sleep(forTimeInterval: 1)
                        return
                    }
                    Log.write("connected on " + place)
                } catch {
                    Log.write("cannot open the link to the pad: \(error)")
                    Thread.sleep(forTimeInterval: 2)
                    return
                }
                linkUp = true
                searchLogged = false
                lastSent = nil
                FnKey.set(false)                    // a reload may have swallowed a key-up
                talkHeld = false
                lastHeard = Date().timeIntervalSince1970
                publish { $0.link = link.kind == "ble" ? .bluetooth : .usb }
            }

            var message: [String: Any] = ["v": built.view ?? NSNull(), "p": request ?? NSNull()]
            let draft = readDraft()
            sendDictationWhenReady(hasDraft: draft != nil, now: now)
            if let draft {
                message["d"] = draft.shown
                message["dn"] = draft.words
            }
            let payload = Sessions.json(message)

            do {
                func send(_ object: [String: Any]) {
                    try? link.send(Sessions.json(object))
                }
                if payload != lastSent || now - lastSendTime > 2 {
                    // Over Bluetooth the typed text ("dx") and the answer on
                    // the READ page ("xx") travel hidden from other radios.
                    var concealed = message
                    var hiding = false
                    if let draft, let hidden = link.conceal(Data(draft.shown.utf8)) {
                        concealed["d"] = nil
                        concealed["dx"] = hidden
                        hiding = true
                    }
                    if var view = built.view, var reading = view["rd"] as? [String: Any],
                       let words = reading["x"] as? String, let hidden = link.conceal(Data(words.utf8)) {
                        reading["x"] = nil
                        reading["xx"] = hidden
                        view["rd"] = reading
                        concealed["v"] = view
                        hiding = true
                    }
                    try link.send(hiding ? Sessions.json(concealed) : payload)
                    lastSent = payload
                    lastSendTime = now
                }

                if let effect = watcher.effect(current: built.current, view: built.view, now: now) {
                    Log.write("effect: \(effect) - \(Sessions.asciiOnly(built.current?["title"]))")
                    send(["fx": effect])
                    play(effect == "done" ? "Glass" : "Submarine")
                }

                let lines = try link.receive(timeout: 0.5)
                if !lines.isEmpty {
                    lastHeard = Date().timeIntervalSince1970
                    for raw in lines {
                        if raw.first == 0x48 {      // "H": heartbeat, with the visible page
                            // "H<page>", or on the READ page "H4 <line> <answer>".
                            let parts = String(decoding: raw.dropFirst(), as: UTF8.self)
                                .split(whereSeparator: \.isWhitespace).map { Int($0) ?? 0 }
                            padPage = parts.first ?? 0
                            if parts.count == 3 {
                                readTop = parts[1]
                                readKey = parts[2]
                            }
                            continue
                        }
                        let line = String(decoding: raw, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                        if line == "PTT1" || line == "PTT0" { talkHeld = line == "PTT1" }
                        handle(line, built: built, send: send)
                    }
                } else if Date().timeIntervalSince1970 - lastHeard > 8 {
                    // The pad sends a heartbeat every 2 s. Silence means the link
                    // went stale (for example after the pad reloaded), so reopen it.
                    throw LinkError("no heartbeat from the pad")
                }
                if talkHeld && link.kind == "ble" && Date().timeIntervalSince1970 - lastHeard > 2 {
                    // Over Bluetooth the pad beats twice a second while the talk
                    // key is held. Two silent seconds mean it has gone out of
                    // range, and the key-up will never arrive.
                    Log.write("talk key: lost touch with the pad, releasing Fn")
                    FnKey.set(false)
                    talkHeld = false
                    publish { $0.talking = false }
                }
            } catch {
                Log.write("pad disconnected: \(error)")
                FnKey.set(false)                    // never leave Fn stuck down
                talkHeld = false
                link.close()
                linkUp = false
                Thread.sleep(forTimeInterval: 1)
            }
        }

        while running {
            autoreleasepool { pass() }
        }

        FnKey.set(false)
        shut(link)
        Spool.clearAlive()
        publish {
            $0.link = .searching
            $0.talking = false
        }
        Log.write("stopped")
    }
}

/// A plain text log in `~/Library/Logs/SessionKeys`. The text in Claude's
/// prompt box is never passed to this.
enum Log {
    static let folder = FileManager.default.homeDirectoryForCurrentUser.path + "/Library/Logs/SessionKeys"
    static let file = folder + "/SessionKeys.log"
    private static let queue = DispatchQueue(label: "sessionkeys.log")
    private static let formatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd HH:mm:ss"
        return formatter
    }()

    static func write(_ text: String) {
        queue.async {
            let line = formatter.string(from: Date()) + " " + text + "\n"
            try? FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
            if let size = (try? FileManager.default.attributesOfItem(atPath: file))?[.size] as? NSNumber,
               size.intValue > 2_000_000 {
                try? FileManager.default.removeItem(atPath: file + ".1")
                try? FileManager.default.moveItem(atPath: file, toPath: file + ".1")
            }
            if let handle = FileHandle(forWritingAtPath: file) {
                handle.seekToEndOfFile()
                handle.write(Data(line.utf8))
                try? handle.close()
            } else {
                FileManager.default.createFile(atPath: file, contents: Data(line.utf8))
            }
        }
    }
}

/// The few choices the app remembers.
enum Preferences {
    static var linkMode: String {
        get { UserDefaults.standard.string(forKey: "linkMode") ?? "auto" }
        set { UserDefaults.standard.set(newValue, forKey: "linkMode") }
    }
    static var sounds: Bool {
        get { UserDefaults.standard.object(forKey: "sounds") as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: "sounds") }
    }
    static var onboarded: Bool {
        get { UserDefaults.standard.bool(forKey: "onboarded") }
        set { UserDefaults.standard.set(newValue, forKey: "onboarded") }
    }
}
