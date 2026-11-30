import XCTest
@testable import SessionKeys

/// Checks that the Swift engine behaves exactly like the Python helper it
/// replaced. The expected values in the key-check tests were printed by
/// `host/transport.py` with the same key and the same "random" numbers.
final class EngineTests: XCTestCase {
    private let key = Data("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef".utf8)

    private func channel() -> SecureChannel {
        let channel = SecureChannel(key: key)
        var supply = [Data(0..<8), Data(16..<24)]
        channel.random = { _ in supply.removeFirst() }
        return channel
    }

    private func text(_ data: Data?) -> String? {
        data.flatMap { String(data: $0, encoding: .utf8) }
    }

    func testKeyCheckMatchesPython() throws {
        let channel = channel()
        XCTAssertEqual(text(channel.hello()), "{\"hi\":\"0001020304050607\"}")
        let reply = Data("K cafebabe01020304 59f6c326d74d021d95c232f7c13fe0fa".utf8)
        XCTAssertEqual(text(try channel.answer(reply)), "{\"ok\":\"ddedb9427597155adea174753230bd2c\"}")
        XCTAssertEqual(text(channel.seal(Data("{\"v\":null}".utf8))), "{\"v\":null}000000010ee89852af392eed")
        XCTAssertEqual(text(channel.seal(Data("{\"fx\":\"done\"}".utf8))), "{\"fx\":\"done\"}0000000223a360a7a5698f21")
        XCTAssertEqual(channel.conceal(Data("Hello from the prompt box, a little longer than thirty-two bytes.".utf8)),
                       "EBESExQVFhe8H8MW9+T7oGgDFtq+YWwPWMfzqemGQloXtujr77wIINypxuJ48HneL8HGM+TqVTVCzjinSWx88IlyFBID2i05qg==")
    }

    func testLinesFromThePadAreCheckedAndNotReplayed() throws {
        let channel = channel()
        _ = channel.hello()
        _ = try channel.answer(Data("K cafebabe01020304 59f6c326d74d021d95c232f7c13fe0fa".utf8))
        let line = Data("PTT1000000058e2e30f933a7d31d".utf8)
        XCTAssertEqual(text(channel.unseal(line)), "PTT1")
        XCTAssertNil(channel.unseal(line), "the same line a second time is a replay")
        XCTAssertNil(channel.unseal(Data("PTT0000000068e2e30f933a7d31d".utf8)), "a changed line must be refused")
    }

    func testAWrongKeyIsRefused() {
        let channel = channel()
        _ = channel.hello()
        XCTAssertThrowsError(try channel.answer(Data("K cafebabe01020304 00000000000000000000000000000000".utf8)))
        XCTAssertNil(channel.seal(Data("x".utf8)), "nothing is sealed before the key check passes")
    }

    func testLinesAreJoinedFromPieces() {
        var lines = LineAssembler()
        XCTAssertEqual(lines.feed(Data("PT".utf8)), [])
        XCTAssertEqual(lines.feed(Data("T1\r\nH0\nJ".utf8)).map { text($0) }, ["PTT1", "H0"])
        XCTAssertEqual(lines.feed(Data("\n".utf8)).map { text($0) }, ["J"])
        XCTAssertEqual(chunks(Data(repeating: 1, count: 400), size: 180).map(\.count), [180, 180, 40])
    }

    func testTextIsCleanedForThePadsFont() {
        XCTAssertEqual(Sessions.asciiOnly("  Fix   the\tbug\n\u{2014} caf\u{e9}  "), "Fix the bug caf")
        XCTAssertEqual(Sessions.asciiOnly(nil), "")
        XCTAssertEqual(Sessions.lineCount(""), 0)
        XCTAssertEqual(Sessions.lineCount("a"), 1)
        XCTAssertEqual(Sessions.lineCount("a\nb\r\nc\n"), 3)
        XCTAssertEqual(Sessions.shortAge(59), "<1m")
        XCTAssertEqual(Sessions.shortAge(3 * 3600 + 5), "3h")
        XCTAssertEqual(Sessions.toolLabel("mcp__server__do_thing", ["file_path": "/a/b/c.swift"]), "do_thing: c.swift")
    }

    func testTheTaskListIsFollowed() {
        var plan = Sessions.applyPlan([], "mcp__ccd_turn__update_plan", ["items": [
            ["content": "One", "status": "in_progress"], ["content": "Two", "status": "pending"],
            ["content": "Three", "status": "pending"],
        ]])
        XCTAssertEqual(plan.map(\.state), ["in_progress", "pending", "pending"])
        plan = Sessions.applyPlan(plan, "mcp__ccd_turn__update_plan", ["advance": true])
        XCTAssertEqual(plan.map(\.state), ["completed", "in_progress", "pending"])
        plan = Sessions.applyPlan(plan, "mcp__ccd_turn__update_plan", ["done": [2], "start": 3])
        XCTAssertEqual(plan.map(\.state), ["completed", "completed", "in_progress"])
        plan = Sessions.applyPlan(plan, Sessions.wrapTool, [:])
        XCTAssertEqual(plan.map(\.state), ["completed", "completed", "completed"])
    }

    func testAnAnswerIsCutIntoLinesForThePad() {
        let answer = """
        ## What changed

        The pad now has a **READ** page \u{2014} see [the guide](https://example.com/a/long/address) for more.
        - First point, which is long enough that it has to run on to a second line
        - Caf\u{e9} \u{2192} done

        ```swift
        let x = 1
        ```
        """
        XCTAssertEqual(Reader.lines(answer), [
            "What changed",
            "",
            "The pad now has a READ page - see the",
            "guide for more.",
            "- First point, which is long enough",
            "  that it has to run on to a second",
            "  line",
            "- Cafe -> done",
            "",
            "let x = 1",
        ])
        XCTAssertEqual(Reader.wrap(String(repeating: "x", count: 80), width: 38).map(\.count), [38, 38, 4])
        XCTAssertEqual(Reader.lines(""), [])
    }

    func testThePadGetsOnlyTheLinesItAskedFor() {
        let answer = (1...30).map { "Line \($0)" }.joined(separator: "\n")
        let first = Reader.window(answer, top: 0, key: 0)
        let key = first["k"] as? Int ?? 0
        XCTAssertNotEqual(key, 0)
        XCTAssertEqual(first["n"] as? Int, 30)
        XCTAssertEqual(first["x"] as? String, (1...9).map { "Line \($0)" }.joined(separator: "\n"))
        let later = Reader.window(answer, top: 12, key: key)
        XCTAssertEqual(later["at"] as? Int, 12)
        XCTAssertEqual((later["x"] as? String)?.hasPrefix("Line 13\n"), true)
        XCTAssertEqual(Reader.window(answer, top: 500, key: key)["at"] as? Int, 21, "never past the last screenful")
        XCTAssertEqual(Reader.window(answer, top: 12, key: key + 1)["at"] as? Int, 0, "a line number for another answer is ignored")
        XCTAssertEqual(Reader.window("", top: 3, key: 0)["n"] as? Int, 0)
    }

    func testATranscriptIsSummarised() throws {
        let path = NSTemporaryDirectory() + "sessionkeys-test-\(UUID().uuidString).jsonl"
        defer { try? FileManager.default.removeItem(atPath: path) }
        let lines = [
            #"{"type":"user","timestamp":"2026-11-29T10:00:00.000Z","message":{"content":"Please fix it"}}"#,
            #"{"type":"assistant","timestamp":"2026-11-29T10:00:05.000Z","message":{"content":[{"type":"text","text":"Looking."},{"type":"tool_use","name":"Edit","input":{"file_path":"/x/main.swift","old_string":"a\nb","new_string":"a\nb\nc"}}]}}"#,
            #"{"type":"assistant","timestamp":"2026-11-29T10:01:00.000Z","message":{"stop_reason":"end_turn","content":[{"type":"tool_use","name":"mcp__ccd_turn__wrap_up","input":{"recap":"r","ask":"Ship it?","actions":[{"label":"Yes, ship"},{"action":"create_pr"}]}},{"type":"text","text":"All done."}]}}"#,
        ]
        // The first two lines, then the third: the summary must come out the
        // same whether the file is read in one go or as it grows.
        try (lines[0] + "\n" + lines[1] + "\n").write(toFile: path, atomically: true, encoding: .utf8)
        let early = try XCTUnwrap(Sessions.analyse(path))
        XCTAssertEqual(early.text, "Looking.")
        XCTAssertEqual(early.hist, ["Edit: main.swift"])
        let handle = try XCTUnwrap(FileHandle(forWritingAtPath: path))
        handle.seekToEndOfFile()
        handle.write(Data((lines[2] + "\n").utf8))
        try handle.close()
        let info = try XCTUnwrap(Sessions.analyse(path))
        XCTAssertEqual(info.kind, "assistant")
        XCTAssertEqual(info.files, ["main.swift"])
        XCTAssertEqual(info.add, 3)
        XCTAssertEqual(info.del, 2)
        XCTAssertEqual(info.text, "All done.")
        XCTAssertEqual(info.ask, "Ship it?")
        XCTAssertEqual(info.choices, ["Yes, ship", "Create pr"])
        XCTAssertEqual(info.hist, ["Edit: main.swift"])
        XCTAssertEqual(info.turnStart, 1_795_946_400)
    }
}
