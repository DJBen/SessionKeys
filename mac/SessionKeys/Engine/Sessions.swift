import Foundation

/// Reads the Claude desktop app's Code sessions and their transcripts, and
/// turns the one you are in into the small "view" the pad displays.
///
/// This is a line-for-line port of the session half of `host/sessionkeys.py`.
/// The pad's firmware expects exactly these keys, so they keep their short
/// names: t, st, age, ph, act, plan, oth, steps, hist, qr, dur, idle, nf,
/// add, del, q, attn.
enum Sessions {
    static let stuckAfter: Double = 5 * 60          // running with no activity this long counts as stuck
    static let forgetAfter: Double = 6 * 3600       // an unfinished turn this old is treated as stopped
    static let othersWindow: Double = 24 * 3600     // other sessions used within this long are counted
    static let tailBytes: UInt64 = 1_000_000        // how much of a transcript's end to read
    static let queueSize = 5                        // other sessions listed on the pad's queue page
    static let idleAfter: Double = 10 * 60          // a finished session this old shows the idle clock

    static let editTools: Set<String> = ["Edit", "Write", "MultiEdit", "NotebookEdit"]
    static let askingTools: Set<String> = ["AskUserQuestion", "ExitPlanMode"]
    static let planTools: Set<String> = ["mcp__ccd_turn__update_plan", "TodoWrite"]
    static let wrapTool = "mcp__ccd_turn__wrap_up"
    static let quietTools: Set<String> = planTools.union([wrapTool, "ToolSearch"])

    static let home = FileManager.default.homeDirectoryForCurrentUser.path
    static let sessionsRoot = home + "/Library/Application Support/Claude/claude-code-sessions"
    static let projectsRoot = home + "/.claude/projects"

    typealias Session = [String: Any]

    // MARK: Loading

    static func number(_ value: Any?) -> Double {
        (value as? NSNumber)?.doubleValue ?? 0
    }

    static func recency(_ session: Session) -> Double {
        max(number(session["lastActivityAt"]), number(session["lastFocusedAt"]))
    }

    private static func children(_ path: String) -> [String] {
        (try? FileManager.default.contentsOfDirectory(atPath: path)) ?? []
    }

    /// Every unarchived desktop Code session, most recently used first.
    /// "Used" means the session did something or you opened it, so the first
    /// one is the session you are in.
    static func load() -> [Session] {
        var sessions: [Session] = []
        for first in children(sessionsRoot) {
            let firstPath = sessionsRoot + "/" + first
            for second in children(firstPath) {
                let secondPath = firstPath + "/" + second
                for name in children(secondPath) where name.hasPrefix("local_") && name.hasSuffix(".json") {
                    guard let object = sessionFile(secondPath + "/" + name) else { continue }
                    if truthy(object["isArchived"]) { continue }
                    guard let id = object["sessionId"] as? String, !id.isEmpty else { continue }
                    sessions.append(object)
                }
            }
        }
        sessions.sort { recency($0) > recency($1) }
        return sessions
    }

    /// Session files are large (the app keeps a lot in them) and there are
    /// dozens, so each one is parsed again only after it has changed.
    private static var sessionFiles: [String: (modified: Date, size: UInt64, session: Session)] = [:]

    private static func sessionFile(_ path: String) -> Session? {
        guard let attributes = try? FileManager.default.attributesOfItem(atPath: path),
              let modified = attributes[.modificationDate] as? Date,
              let size = (attributes[.size] as? NSNumber)?.uint64Value else { return nil }
        if let known = sessionFiles[path], known.modified == modified, known.size == size {
            return known.session
        }
        guard let data = FileManager.default.contents(atPath: path),
              let object = try? JSONSerialization.jsonObject(with: data) as? Session else { return nil }
        if sessionFiles.count > 500 { sessionFiles.removeAll() }
        // Only the few fields the pad needs are kept, not the whole file.
        var slim: Session = [:]
        for key in ["sessionId", "cliSessionId", "title", "isArchived", "lastActivityAt", "lastFocusedAt",
                    "latestUserFrameAt"] {
            if let value = object[key] { slim[key] = value }
        }
        sessionFiles[path] = (modified, size, slim)
        return slim
    }

    static func truthy(_ value: Any?) -> Bool {
        if let flag = value as? Bool { return flag }
        if let number = value as? NSNumber { return number.doubleValue != 0 }
        if let text = value as? String { return !text.isEmpty }
        return false
    }

    static func modified(_ path: String) -> Double? {
        guard let attributes = try? FileManager.default.attributesOfItem(atPath: path),
              let date = attributes[.modificationDate] as? Date else { return nil }
        return date.timeIntervalSince1970
    }

    /// Where each session's transcript was last found. Looking it up means
    /// listing every project folder, so the answer is kept for a few seconds.
    private static var transcripts: [String: (path: String?, checked: Double)] = [:]

    static func transcriptPath(_ session: Session) -> String? {
        guard let cliID = session["cliSessionId"] as? String, !cliID.isEmpty else { return nil }
        let now = Date().timeIntervalSince1970
        if let known = transcripts[cliID], now - known.checked < (known.path == nil ? 3 : 15) {
            return known.path
        }
        let found = findTranscript(cliID)
        transcripts[cliID] = (found, now)
        return found
    }

    private static func findTranscript(_ cliID: String) -> String? {
        var best: (String, Double)?
        for project in children(projectsRoot) {
            let path = projectsRoot + "/" + project + "/" + cliID + ".jsonl"
            if let time = modified(path), best == nil || time > best!.1 {
                best = (path, time)
            }
        }
        return best?.0
    }

    // MARK: Small helpers

    private static let stampWithFraction: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter
    }()
    private static let stampPlain = ISO8601DateFormatter()

    static func parseTime(_ stamp: Any?) -> Double? {
        guard let text = stamp as? String else { return nil }
        if let date = stampWithFraction.date(from: text) ?? stampPlain.date(from: text) {
            return date.timeIntervalSince1970
        }
        return nil
    }

    /// Only the characters the pad's built-in font can draw, with runs of
    /// blanks squeezed to one.
    static func asciiOnly(_ value: Any?) -> String {
        let text: String
        switch value {
        case let string as String: text = string
        case nil, is NSNull: text = ""
        case let other?: text = "\(other)"
        }
        var cleaned = String.UnicodeScalarView()
        for scalar in text.unicodeScalars {
            cleaned.append(scalar.value >= 32 && scalar.value < 127 ? scalar : " ")
        }
        return String(cleaned).split(separator: " ", omittingEmptySubsequences: true).joined(separator: " ")
    }

    static func clip(_ text: String, _ count: Int) -> String {
        text.count > count ? String(text.prefix(count)) : text
    }

    /// The number of lines Python's `str.splitlines()` would return.
    static func lineCount(_ value: Any?) -> Int {
        guard let text = value as? String, !text.isEmpty else { return 0 }
        let parts = text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline)
        return parts.last?.isEmpty == true ? parts.count - 1 : parts.count
    }

    /// A short human description of one tool call.
    static func toolLabel(_ name: String, _ input: Any?) -> String {
        let short = name.hasPrefix("mcp__") ? (name.components(separatedBy: "__").last ?? name) : name
        let fields = input as? [String: Any] ?? [:]
        var detail = ""
        for key in ["description", "file_path", "command", "pattern", "query", "url", "prompt", "skill", "path"] {
            if let value = fields[key] as? String,
               !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                detail = (key == "file_path" || key == "path") ? (value as NSString).lastPathComponent : value
                break
            }
        }
        return asciiOnly(detail.isEmpty ? short : "\(short): \(detail)")
    }

    // MARK: The task list

    struct Step {
        var text: String
        var state: String
    }

    /// Follow the task-list tool calls so we know the current step.
    static func applyPlan(_ plan: [Step], _ name: String, _ input: Any?) -> [Step] {
        guard let fields = input as? [String: Any] else { return plan }
        var plan = plan
        if name == "TodoWrite" {
            if let todos = fields["todos"] as? [Any] {
                return todos.compactMap { $0 as? [String: Any] }.map {
                    Step(text: asciiOnly($0["content"]), state: $0["status"] as? String ?? "pending")
                }
            }
            return plan
        }
        if name == wrapTool {
            return plan.map { Step(text: $0.text, state: "completed") }
        }
        if let items = fields["items"] as? [Any] {
            return items.compactMap { $0 as? [String: Any] }.map {
                Step(text: asciiOnly($0["content"]), state: $0["status"] as? String ?? "pending")
            }
        }
        if truthy(fields["advance"]) {
            var advanced = false
            for index in plan.indices {
                if plan[index].state == "in_progress" && !advanced {
                    plan[index].state = "completed"
                    advanced = true
                } else if plan[index].state == "pending" && advanced {
                    plan[index].state = "in_progress"
                    break
                }
            }
        }
        for value in fields["done"] as? [Any] ?? [] {
            if let number = (value as? NSNumber)?.intValue, number >= 1, number <= plan.count {
                plan[number - 1].state = "completed"
            }
        }
        if let start = (fields["start"] as? NSNumber)?.intValue, start >= 1, start <= plan.count {
            for index in plan.indices where plan[index].state == "in_progress" {
                plan[index].state = "completed"
            }
            plan[start - 1].state = "in_progress"
        }
        return plan
    }

    // MARK: Reading a transcript

    final class Info {
        var kind: String?
        var stamp: Double?
        var tools: [String] = []
        var stop: String?
        var interrupted = false
        var text = ""
        var full = ""               // the same words, whole, for the pad's READ page
        var tool = ""
        var toolName = ""
        var question = ""
        var plan: [Step] = []
        var lastIsTool = false
        var hist: [String] = []
        var files: [String] = []
        var ask = ""
        var choices: [String] = []
        var add = 0
        var del = 0
        var turnStart: Double?
    }

    private struct Cached {
        var modified: Date
        var size: UInt64
        var offset: UInt64          // how far into the file has been read
        var info: Info
    }
    private static var cache: [String: Cached] = [:]

    /// Summarise a transcript. The first look reads the end of the file;
    /// after that only the lines added since are read, so a session that is
    /// writing constantly costs very little to follow.
    static func analyse(_ path: String) -> Info? {
        guard let attributes = try? FileManager.default.attributesOfItem(atPath: path),
              let modified = attributes[.modificationDate] as? Date,
              let size = (attributes[.size] as? NSNumber)?.uint64Value else { return nil }
        let known = cache[path]
        if let known, known.modified == modified, known.size == size { return known.info }
        guard let handle = FileHandle(forReadingAtPath: path) else { return nil }
        defer { try? handle.close() }

        // Carry on from where the last look stopped, unless the file shrank
        // (it was rewritten) or far more was added than is worth reading.
        let info: Info
        var start: UInt64
        if let known, size >= known.offset, size - known.offset <= tailBytes {
            info = known.info
            start = known.offset
        } else {
            info = Info()
            start = size > tailBytes ? size - tailBytes : 0
        }
        try? handle.seek(toOffset: start)
        guard let data = try? handle.readToEnd() else { return nil }
        // Only whole lines are taken; a line still being written waits.
        let whole = data.lastIndex(of: 0x0A).map { data[data.startIndex...$0] } ?? Data()
        for lineData in whole.split(separator: 0x0A, omittingEmptySubsequences: true) {
            fold(lineData, into: info)
        }
        start += UInt64(whole.count)
        if cache.count > 200 { cache.removeAll() }
        cache[path] = Cached(modified: modified, size: size, offset: start, info: info)
        return info
    }

    /// Take one line of a transcript into the running summary.
    private static func fold(_ lineData: Data, into info: Info) {
        do {
            guard lineData.first == 0x7B,       // "{"
                  let entry = try? JSONSerialization.jsonObject(with: lineData) as? [String: Any]
            else { return }
            if truthy(entry["isSidechain"]) { return }
            let kind = entry["type"] as? String
            let isStop = kind == "system" && entry["subtype"] as? String == "stop_hook_summary"
            guard kind == "user" || kind == "assistant" || isStop else { return }
            let message = entry["message"] as? [String: Any] ?? [:]
            let content = message["content"]
            let blocks = (content as? [Any] ?? []).compactMap { $0 as? [String: Any] }
            info.kind = isStop ? "stop" : kind
            info.stamp = parseTime(entry["timestamp"]) ?? info.stamp
            info.tools = []
            info.stop = message["stop_reason"] as? String
            info.interrupted = false

            if kind == "assistant" {
                for block in blocks {
                    let type = block["type"] as? String
                    if type == "text", let words = block["text"] as? String,
                       !words.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        info.text = clip(asciiOnly(words), 200)
                        info.full = clip(words, Reader.mostCharacters)
                        info.lastIsTool = false
                    } else if type == "tool_use" {
                        let name = block["name"] as? String ?? ""
                        let input = block["input"]
                        info.tools.append(name)
                        if planTools.contains(name) || name == wrapTool {
                            info.plan = applyPlan(info.plan, name, input)
                        }
                        if name == wrapTool {
                            // The question and answer buttons the app shows at the
                            // end of a turn; the pad mirrors them as quick replies.
                            let wrap = input as? [String: Any] ?? [:]
                            info.ask = clip(asciiOnly(wrap["ask"]), 185)
                            info.choices = []
                            for action in (wrap["actions"] as? [Any] ?? []).compactMap({ $0 as? [String: Any] }) {
                                var words = action["label"] as? String ?? ""
                                if words.isEmpty {
                                    words = (action["action"] as? String ?? "")
                                        .replacingOccurrences(of: "_", with: " ")
                                    words = words.prefix(1).uppercased() + words.dropFirst().lowercased()
                                }
                                words = clip(asciiOnly(words), 24)
                                if !words.isEmpty { info.choices.append(words) }
                            }
                        }
                        if name == "AskUserQuestion" {
                            let questions = (input as? [String: Any])?["questions"] as? [Any] ?? []
                            let first = questions.first as? [String: Any] ?? [:]
                            info.question = clip(asciiOnly(first["question"]), 200)
                        }
                        if !quietTools.contains(name) {
                            info.tool = clip(toolLabel(name, input), 200)
                            info.toolName = name
                            info.lastIsTool = true
                            info.hist.append(clip(info.tool, 80))
                            if info.hist.count > 30 { info.hist.removeFirst(info.hist.count - 30) }
                            if editTools.contains(name) {
                                let edit = input as? [String: Any] ?? [:]
                                let base = asciiOnly(((edit["file_path"] as? String ?? "") as NSString).lastPathComponent)
                                if !base.isEmpty && !info.files.contains(base) { info.files.append(base) }
                                // A rough count of lines written and replaced.
                                let changes = [edit] + (edit["edits"] as? [Any] ?? []).compactMap { $0 as? [String: Any] }
                                for change in changes {
                                    let new = (change["new_string"] as? String).flatMap { $0.isEmpty ? nil : $0 }
                                        ?? change["content"] as? String
                                    info.add += lineCount(new)
                                    info.del += lineCount(change["old_string"])
                                }
                            }
                        }
                    }
                }
            } else if kind == "user" {
                let hasText = blocks.contains { $0["type"] as? String == "text" }
                let text: String
                if let plain = content as? String {
                    text = plain
                } else {
                    text = blocks.filter { $0["type"] as? String == "text" }
                        .map { $0["text"] as? String ?? "" }.joined(separator: " ")
                }
                if text.contains("[Request interrupted") {
                    info.interrupted = true
                } else if content is String || hasText {
                    // A new prompt from the person starts a fresh turn. A finished
                    // task list is cleared so it does not linger as "all steps
                    // done"; an unfinished one is kept, since a follow-up often
                    // continues it.
                    if info.plan.allSatisfy({ $0.state == "completed" }) { info.plan = [] }
                    info.hist = []
                    info.files = []
                    info.add = 0
                    info.del = 0
                    info.turnStart = parseTime(entry["timestamp"])
                    info.ask = ""
                    info.choices = []
                    info.text = ""
                    info.full = ""
                    info.tool = ""
                    info.lastIsTool = false
                }
            }
        }
    }


    // MARK: Status

    /// (status, seconds, transcript summary) for one session.
    static func state(_ session: Session, _ now: Double) -> (String, Double, Info?) {
        let path = transcriptPath(session)
        var activity = number(session["lastActivityAt"]) / 1000
        let info = path.flatMap { analyse($0) }
        guard let info, let kind = info.kind, let path else {
            return ("stopped", now - activity, info)
        }
        activity = max(activity, modified(path) ?? 0)
        let stamp = info.stamp ?? activity
        let idle = now - activity

        if kind == "stop" { return ("completed", now - stamp, info) }
        if kind == "assistant" {
            if info.tools.contains(where: { askingTools.contains($0) }) {
                return ("needs_input", now - stamp, info)
            }
            if info.tools.isEmpty && (info.stop == "end_turn" || info.stop == "stop_sequence") {
                return ("completed", now - stamp, info)
            }
        } else if info.interrupted {
            return ("stopped", now - stamp, info)
        }
        if idle > forgetAfter { return ("stopped", idle, info) }
        if idle > stuckAfter { return ("stuck", idle, info) }
        let turnStart = number(session["latestUserFrameAt"]) / 1000
        return ("running", turnStart > 0 ? now - turnStart : idle, info)
    }

    private static let phases: [([String], String)] = [
        (["Bash", "BashOutput", "KillShell"], "Running a command"),
        (["Edit", "Write", "NotebookEdit", "MultiEdit"], "Editing files"),
        (["Read", "Grep", "Glob", "LS"], "Reading files"),
        (["WebSearch", "WebFetch"], "Searching the web"),
        (["Agent", "Task", "Workflow"], "Running a subagent"),
        (["Skill"], "Loading a skill"),
        (["Artifact"], "Publishing a page"),
    ]

    /// A few words for what Claude is doing right now in a running turn.
    static func phase(_ info: Info?) -> String {
        guard let info, info.lastIsTool else { return "Thinking" }
        let name = info.toolName
        for (names, words) in phases where names.contains(name) { return words }
        if name.contains("Browser") || name.contains("chrome") { return "Using the browser" }
        if name.contains("computer-use") || name.contains("Simulator") { return "Using the computer" }
        if name.hasPrefix("mcp__") { return "Using a connector" }
        return "Using a tool"
    }

    static func shortAge(_ seconds: Double) -> String {
        let seconds = max(0, Int(seconds))
        if seconds < 60 { return "<1m" }        // no seconds, so the screen is not redrawn every second
        if seconds < 3600 { return "\(seconds / 60)m" }
        if seconds < 86400 { return "\(seconds / 3600)h" }
        return "\(seconds / 86400)d"
    }

    // MARK: The view for the pad

    struct Built {
        var view: [String: Any]?
        var current: Session?
        var queue: [Session] = []
    }

    /// The preview of the current session, plus the queue of other sessions.
    /// `readTop` and `readKey` are the line the pad's READ page wants at the
    /// top, and the answer it believes it is scrolling through.
    static func build(_ sessions: [Session], now: Double, page: Int = 0,
                      readTop: Int = 0, readKey: Int = 0,
                      quickReplies: [String] = []) -> Built {
        guard let current = sessions.first else { return Built() }
        let (status, age, info) = state(current, now)
        let running = status == "running" || status == "stuck"
        let title = asciiOnly(current["title"])
        var view: [String: Any] = [
            "t": title.isEmpty ? "Untitled session" : title,
            "st": status,
            "age": shortAge(age),
            "ph": running ? phase(info) : "",
            "act": "",
            "plan": NSNull(),
            "oth": "",
        ]
        if let info {
            var act: String
            if status == "needs_input" && !info.question.isEmpty {
                act = info.question
            } else if running && info.lastIsTool {
                act = info.tool
            } else {
                act = info.text.isEmpty ? info.tool : info.text
            }
            view["act"] = clip(act, 185)
            let plan = info.plan
            if !plan.isEmpty {
                let done = plan.filter { $0.state == "completed" }.count
                var currentStep = plan.first { $0.state == "in_progress" }?.text ?? ""
                if currentStep.isEmpty && done == plan.count { currentStep = "All steps done" }
                view["plan"] = [done, plan.count, clip(currentStep, 60)] as [Any]
                // The whole list for the plan page: [text, 0 pending / 1 now / 2 done].
                var steps: [[Any]] = plan.map {
                    [clip($0.text, 34), $0.state == "completed" ? 2 : ($0.state == "in_progress" ? 1 : 0)]
                }
                if steps.count > 8 {            // keep the current step in view
                    let nowAt = steps.firstIndex { $0[1] as? Int == 1 } ?? done
                    let start = max(0, min(nowAt - 2, steps.count - 8))
                    steps = Array(steps[start..<start + 8])
                }
                if page == 1 {                  // details are sent only for the visible page,
                    view["steps"] = steps       // because the pad has very little memory
                }
            }
            if page == 2 {
                view["hist"] = info.hist.suffix(8).reversed().map { clip($0, 37) }
            }
            if page == 4 {
                view["rd"] = Reader.window(info.full, top: readTop, key: readKey)
            }
        }
        if status == "completed" || status == "stopped" {
            // Mirror the app's own answer buttons when the turn ended with a
            // question; otherwise offer the standard quick replies.
            var hasReplies = false
            if let info, !info.choices.isEmpty {
                view["qr"] = Array(info.choices.prefix(3))
                hasReplies = true
                if !info.ask.isEmpty { view["act"] = info.ask }
            } else if !quickReplies.isEmpty {
                view["qr"] = quickReplies
                hasReplies = true
            }
            if let info, status == "completed", let start = info.turnStart, start > 0,
               let stamp = info.stamp, stamp > 0 {
                view["dur"] = shortAge(stamp - start)
            }
            if age >= idleAfter && !hasReplies {
                let formatter = DateFormatter()
                formatter.locale = Locale(identifier: "en_US_POSIX")
                formatter.dateFormat = "HH:mm"
                view["idle"] = formatter.string(from: Date(timeIntervalSince1970: now))  // the pad shows a clock
            }
        }
        if let info {
            view["nf"] = info.files.count
            view["add"] = info.add
            view["del"] = info.del
        }

        let order = ["needs_input": 0, "stuck": 1, "running": 2, "completed": 3, "stopped": 4]
        var counts: [String: Int] = [:]
        var queue: [(Int, Double, Session, String, Double)] = []
        for other in sessions.dropFirst() {
            if now - recency(other) / 1000 > othersWindow { continue }
            let (otherStatus, otherAge, _) = state(other, now)
            counts[otherStatus, default: 0] += 1
            queue.append((order[otherStatus] ?? 9, -recency(other), other, otherStatus, otherAge))
        }
        queue.sort { ($0.0, $0.1) < ($1.0, $1.1) }
        queue = Array(queue.prefix(queueSize))
        if page == 3 {
            view["q"] = queue.map { item -> [String: Any] in
                let name = asciiOnly(item.2["title"])
                return ["t": clip(name.isEmpty ? "Untitled" : name, 28), "st": item.3, "age": shortAge(item.4)]
            }
        }
        let words = [("needs_input", "need you"), ("stuck", "stuck"), ("running", "running")]
        let parts = words.compactMap { key, word in counts[key].map { "\($0) \(word)" } }
        view["oth"] = parts.isEmpty ? "" : "Others: " + parts.joined(separator: ", ")
        view["attn"] = (counts["needs_input"] ?? 0) + (counts["stuck"] ?? 0) > 0
        return Built(view: view, current: current, queue: queue.map { $0.2 })
    }

    /// Compact JSON with keys in a fixed order, so two equal views compare equal.
    static func json(_ object: Any) -> Data {
        (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys, .withoutEscapingSlashes])) ?? Data()
    }
}
