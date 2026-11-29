import Foundation

/// Permission requests travel between Claude Code's hook and the app as small
/// files in `~/.sessionkeys`: the hook writes a request, the app shows it on
/// the pad, and the pad's answer is written back for the hook to read.
enum Spool {
    static let root = FileManager.default.homeDirectoryForCurrentUser.path + "/.sessionkeys"
    static let requests = root + "/requests"
    static let answers = root + "/answers"
    static let alive = root + "/alive"

    /// The oldest live permission request waiting for an answer, if any.
    static func pendingRequest(now: Double) -> [String: Any]? {
        var oldest: [String: Any]?
        let names = (try? FileManager.default.contentsOfDirectory(atPath: requests)) ?? []
        for name in names where name.hasSuffix(".json") {
            let path = requests + "/" + name
            guard let data = FileManager.default.contents(atPath: path),
                  let request = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let pid = (request["pid"] as? NSNumber)?.int32Value,
                  request["id"] is String,
                  kill(pid, 0) == 0             // is the waiting hook still alive?
            else {
                try? FileManager.default.removeItem(atPath: path)
                continue
            }
            let time = Sessions.number(request["time"])
            if now - time > 900 { continue }
            if oldest == nil || time < Sessions.number(oldest?["time"]) { oldest = request }
        }
        guard let oldest, let id = oldest["id"] as? String else { return nil }
        var request: [String: Any] = [
            "id": id,
            "tool": Sessions.clip(Sessions.asciiOnly(oldest["tool"]), 24),
            "text": Sessions.clip(Sessions.asciiOnly(oldest["text"]), 220),
        ]
        if let options = oldest["options"] as? [Any], !options.isEmpty {
            request["opts"] = options.prefix(4).map { Sessions.clip(Sessions.asciiOnly($0), 36) }
        }
        return request
    }

    /// Hand the pad's answer to the waiting hook: {"allow": bool} or {"option": n}.
    static func answer(_ id: String, _ answer: [String: Any]) {
        guard !id.isEmpty, id.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber) }) else { return }
        try? FileManager.default.createDirectory(atPath: answers, withIntermediateDirectories: true)
        let temp = answers + "/" + id + ".tmp"
        let final = answers + "/" + id + ".json"
        guard FileManager.default.createFile(atPath: temp, contents: Sessions.json(answer)) else { return }
        _ = rename(temp, final)
    }

    /// Tell the hook the app is running, so it knows the pad can be asked.
    static func touchAlive() {
        try? FileManager.default.createDirectory(atPath: requests, withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: alive, contents: Data("\(Date().timeIntervalSince1970)".utf8))
    }

    static func clearAlive() {
        try? FileManager.default.removeItem(atPath: alive)
    }

    static var appRunning: Bool {
        guard let modified = Sessions.modified(alive) else { return false }
        return Date().timeIntervalSince1970 - modified < 10
    }
}

/// Claude Code's PermissionRequest hook, run as
/// `SessionKeys.app/Contents/MacOS/SessionKeys --permission-hook`.
///
/// When Claude Code is about to ask something, this shows it on the pad and
/// waits for a press there. It never decides by itself:
///
///   - permission request, pad says APPROVE -> the tool call is allowed
///   - permission request, pad says DENY    -> the tool call is denied
///   - multiple-choice question, pad button -> that option is the answer
///   - no press in time, or the app is not running -> prints nothing, so
///     Claude Code falls back to its normal prompt
enum PermissionHook {
    static let waitSeconds = 100.0          // keep below the hook timeout set in settings (120)

    private static func describe(_ input: Any?) -> String {
        guard let fields = input as? [String: Any] else { return "\(input ?? "")" }
        for key in ["command", "file_path", "url", "path", "query", "prompt"] {
            if let value = fields[key] as? String,
               !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return value }
        }
        return Sessions.clip(String(data: Sessions.json(fields), encoding: .utf8) ?? "", 300)
    }

    /// (question text, option labels) if this is one simple question.
    private static func singleQuestion(_ input: Any?) -> (String, [String])? {
        guard let questions = (input as? [String: Any])?["questions"] as? [Any], questions.count == 1,
              let question = questions[0] as? [String: Any] else { return nil }
        let labels = (question["options"] as? [Any] ?? []).compactMap { ($0 as? [String: Any])?["label"] as? String }
            .filter { !$0.isEmpty }
        if Sessions.truthy(question["multiSelect"]) || labels.count < 2 || labels.count > 4 { return nil }
        return (question["question"] as? String ?? "", labels)
    }

    private static func waitForAnswer(_ request: [String: Any], id: String, seconds: Double) -> [String: Any]? {
        let requestPath = Spool.requests + "/" + id + ".json"
        let answerPath = Spool.answers + "/" + id + ".json"
        try? FileManager.default.createDirectory(atPath: Spool.requests, withIntermediateDirectories: true)
        FileManager.default.createFile(atPath: requestPath, contents: Sessions.json(request))
        defer {
            try? FileManager.default.removeItem(atPath: requestPath)
            try? FileManager.default.removeItem(atPath: answerPath)
        }
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline && Spool.appRunning {
            if let data = FileManager.default.contents(atPath: answerPath),
               let answer = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                return answer
            }
            Thread.sleep(forTimeInterval: 0.15)
        }
        return nil
    }

    static func run(arguments: [String]) {
        let testing = arguments.contains("--test") || arguments.contains("--test-question")
        var event: [String: Any]
        if arguments.contains("--test-question") {
            event = ["tool_name": "AskUserQuestion", "tool_input": ["questions": [[
                "question": "Which fruit should the test pick?", "header": "Test", "multiSelect": false,
                "options": [["label": "Apple"], ["label": "Banana"], ["label": "Cherry"]],
            ]]]]
        } else if testing {
            event = ["tool_name": "Bash", "tool_input": ["command": "echo 'SessionKeys approval test'"]]
        } else {
            let input = FileHandle.standardInput.readDataToEndOfFile()
            guard let parsed = try? JSONSerialization.jsonObject(with: input) as? [String: Any] else { return }
            event = parsed
        }
        var seconds = testing ? 30.0 : waitSeconds
        if let index = arguments.firstIndex(of: "--wait"), index + 1 < arguments.count,
           let value = Double(arguments[index + 1]) {
            seconds = value
        }
        guard Spool.appRunning else {
            if testing { print("SessionKeys is not running, so the hook would stay silent.") }
            return
        }

        let toolName = event["tool_name"] as? String ?? "?"
        let toolInput = event["tool_input"]
        let id = String(UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(8))
        var request: [String: Any] = ["id": id, "pid": getpid(), "time": Date().timeIntervalSince1970]
        let question = toolName == "AskUserQuestion" ? singleQuestion(toolInput) : nil
        if toolName == "AskUserQuestion" && question == nil { return }      // several questions: use the app
        if let question {
            request["tool"] = "Question"
            request["text"] = question.0
            request["options"] = question.1
        } else {
            request["tool"] = toolName
            request["text"] = describe(toolInput)
        }
        if testing {
            print("Request \(id) is on the pad. Waiting up to \(Int(seconds)) s for a press...")
            fflush(stdout)
        }
        guard let answer = waitForAnswer(request, id: id, seconds: seconds) else {
            if testing { print("No press on the pad. The normal prompt would be used.") }
            return
        }

        let decision: [String: Any]
        let summary: String
        if let question, let option = (answer["option"] as? NSNumber)?.intValue,
           option >= 0, option < question.1.count {
            var updated = toolInput as? [String: Any] ?? [:]
            updated["answers"] = [question.0: question.1[option]]
            decision = ["behavior": "allow", "updatedInput": updated]
            summary = "answered: " + question.1[option]
        } else if question == nil, let allow = answer["allow"] as? Bool {
            decision = allow ? ["behavior": "allow"]
                : ["behavior": "deny", "message": "Denied from the SessionKeys pad."]
            summary = allow ? "APPROVE" : "DENY"
        } else {
            return
        }
        if testing { print("Pad", summary) }
        let output: [String: Any] = ["hookSpecificOutput": ["hookEventName": "PermissionRequest", "decision": decision]]
        print(String(data: Sessions.json(output), encoding: .utf8) ?? "")
    }
}
