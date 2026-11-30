import Foundation

/// Claude's whole answer, cut into lines for the pad's READ page.
///
/// The pad has very little memory, so the answer stays here. The pad says
/// which line it wants at the top of its screen, and gets back only the
/// lines that fit on it. Scrolling is the pad asking for a different window.
enum Reader {
    static let columns = 38                 // letters across the pad's screen
    static let rows = 9                     // lines on the pad's screen
    static let mostCharacters = 20_000      // of an answer that are kept
    static let mostLines = 800

    private static var wrapped: (source: String, lines: [String], key: Int) = ("", [], 0)

    /// The part of the view that fills the READ page: an id for this answer
    /// (`k`), how many lines it has (`n`), the first line sent (`at`) and
    /// the lines themselves (`x`).
    ///
    /// The pad's line number is only believed if it names this answer; for
    /// a new answer the page starts again from the top.
    static func window(_ answer: String, top: Int, key: Int) -> [String: Any] {
        if answer != wrapped.source {
            let lines = Reader.lines(answer)
            wrapped = (answer, lines, lines.isEmpty ? 0 : Reader.key(answer))
        }
        let lines = wrapped.lines
        let last = max(0, lines.count - rows)
        let at = key == wrapped.key ? min(max(0, top), last) : 0
        return [
            "k": wrapped.key,
            "n": lines.count,
            "at": at,
            "x": lines[min(at, lines.count)..<min(at + rows, lines.count)].joined(separator: "\n"),
        ]
    }

    /// A small number that changes when the answer does. Never 0.
    static func key(_ answer: String) -> Int {
        var sum: UInt32 = 5381
        for byte in answer.utf8 { sum = sum &* 33 &+ UInt32(byte) }
        return Int(sum % 99_991) + 1
    }

    /// The answer as plain lines no wider than the pad's screen.
    static func lines(_ answer: String, width: Int = columns) -> [String] {
        var out: [String] = []
        for raw in answer.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline) {
            if raw.drop(while: { $0 == " " }).hasPrefix("```") { continue }   // code fence
            let line = plain(String(raw))
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if !trimmed.isEmpty && trimmed.allSatisfy({ "|-: ".contains($0) }) && trimmed.contains("-") {
                continue                                                    // rule under a table's heading, or a divider
            }
            if trimmed.isEmpty {
                if out.last?.isEmpty == false { out.append("") }            // one blank line between paragraphs
                continue
            }
            out.append(contentsOf: wrap(line, width: width))
            if out.count >= mostLines { break }
        }
        while out.last?.isEmpty == true { out.removeLast() }
        return Array(out.prefix(mostLines))
    }

    /// One line of the answer with its markdown marks removed, in letters
    /// the pad's font has.
    static func plain(_ line: String) -> String {
        var text = line
        for (mark, with) in swaps { text = text.replacingOccurrences(of: mark, with: with) }
        text = text.replacingOccurrences(of: #"!?\[([^\]]*)\]\([^)]*\)"#, with: "$1", options: .regularExpression)   // links
        text = text.replacingOccurrences(of: #"^(\s*)#{1,6}\s+"#, with: "$1", options: .regularExpression)             // headings
        text = text.replacingOccurrences(of: #"\*\*|__|`"#, with: "", options: .regularExpression)                     // bold, code
        text = text.folding(options: .diacriticInsensitive, locale: nil)                                             // cafe for café
        var cleaned = String.UnicodeScalarView()
        for scalar in text.unicodeScalars {
            if scalar.value == 9 {
                cleaned.append(contentsOf: "  ".unicodeScalars)
            } else if scalar.value >= 32 && scalar.value < 127 {
                cleaned.append(scalar)
            }
        }
        var result = String(cleaned)
        while result.last == " " { result.removeLast() }
        return result
    }

    private static let swaps: [(String, String)] = [
        ("\u{2018}", "'"), ("\u{2019}", "'"), ("\u{201C}", "\""), ("\u{201D}", "\""),
        ("\u{2013}", "-"), ("\u{2014}", " - "), ("\u{2026}", "..."), ("\u{2022}", "-"),
        ("\u{2192}", "->"), ("\u{2190}", "<-"), ("\u{00D7}", "x"), ("\u{2265}", ">="),
        ("\u{2264}", "<="), ("\u{2260}", "!="), ("\u{2713}", "[x]"), ("\u{2714}", "[x]"),
        ("\u{00A0}", " "), ("\u{202F}", " "),
    ]

    /// Break one line at spaces. A list item's later lines are set in under
    /// its words, not under its bullet.
    static func wrap(_ line: String, width: Int) -> [String] {
        let indent = min(line.prefix { $0 == " " }.count, 6)
        var rest = Substring(line.dropFirst(line.prefix { $0 == " " }.count))
        var lead = String(repeating: " ", count: indent)
        var hang = lead
        if let mark = rest.range(of: #"^([-*+]|\d{1,2}[.)])\s+"#, options: .regularExpression) {
            let bullet = rest[mark].trimmingCharacters(in: .whitespaces)
            lead += (bullet == "*" || bullet == "+" ? "-" : bullet) + " "
            hang = String(repeating: " ", count: lead.count)
            rest = rest[mark.upperBound...]
        }
        var out: [String] = []
        var current = lead
        var empty = true
        for piece in rest.split(separator: " ", omittingEmptySubsequences: true) {
            var word = piece
            while true {
                let room = width - current.count - (empty ? 0 : 1)
                if word.count <= room {
                    current += (empty ? "" : " ") + word
                    empty = false
                    break
                }
                if empty {                      // a word longer than a whole line
                    current += word.prefix(max(1, room))
                    word = word.dropFirst(max(1, room))
                }
                out.append(current)
                current = hang
                empty = true
                if word.isEmpty { break }
            }
        }
        if !empty { out.append(current) }
        return out
    }
}
