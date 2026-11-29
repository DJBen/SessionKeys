import CryptoKit
import Foundation

/// How the app reaches the pad: USB serial or Bluetooth Low Energy.
/// Every transport offers the same calls, so the engine does not care which
/// one is in use. A port of `host/transport.py`.
protocol Transport: AnyObject {
    var kind: String { get }
    /// Whether every failed search is worth a log line.
    var announceSearch: Bool { get }
    /// Connect. Returns a description, or nil if the pad is not there yet.
    func open() throws -> String?
    /// Send one line, without the newline.
    func send(_ line: Data) throws
    /// Wait up to `timeout` seconds; returns the complete lines that arrived.
    func receive(timeout: Double) throws -> [Data]
    /// Drop the link. `open()` may be called again.
    func close()
    /// Hide a short piece of text from other radios (Bluetooth only).
    func conceal(_ text: Data) -> String?
}

extension Transport {
    func conceal(_ text: Data) -> String? { nil }
}

struct LinkError: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

enum Link {
    static let chunk = 180          // must match CHUNK in firmware/padlink.py
    static let maxLine = 4096       // longer "lines" from the radio are thrown away
}

/// Joins pieces that arrive in any sizes back into whole lines.
struct LineAssembler {
    private var pending = Data()
    var limit = Link.maxLine

    mutating func feed(_ data: Data) -> [Data] {
        pending.append(data)
        var lines: [Data] = []
        while let newline = pending.firstIndex(of: 0x0A) {
            var line = pending[pending.startIndex..<newline]
            pending = Data(pending[pending.index(after: newline)...])
            if line.last == 0x0D { line = line.dropLast() }
            if line.count <= limit { lines.append(Data(line)) }
        }
        if pending.count > limit { pending = Data() }       // never a real line: start over
        return lines
    }

    mutating func clear() { pending = Data() }
}

func chunks(_ data: Data, size: Int) -> [Data] {
    let size = max(1, size)
    return stride(from: 0, to: data.count, by: size).map {
        data.subdata(in: $0..<min($0 + size, data.count))
    }
}

/// The Mac's half of the shared-key check used over Bluetooth.
///
/// Both ends hold the same secret key. On connecting they each prove they
/// know it without sending it (hello / answer), and agree on a fresh key for
/// this connection. After that every line carries a counter and a keyed
/// checksum, so lines cannot be forged, altered or replayed by anyone else
/// in radio range. The pad's half is in `firmware/padlink.py`.
final class SecureChannel {
    private let key: Data
    private var session: Data?
    private var nonce = Data()
    private var sent = 0
    private var seen = 0
    /// Replaced in tests to make the random parts repeatable.
    var random: (Int) -> Data = { count in
        var bytes = [UInt8](repeating: 0, count: count)
        _ = SecRandomCopyBytes(kSecRandomDefault, count, &bytes)
        return Data(bytes)
    }

    init(key: Data) { self.key = key }

    var ready: Bool { session != nil }

    static func mac(_ key: Data, _ parts: Data...) -> Data {
        var hmac = HMAC<SHA256>(key: SymmetricKey(data: key))
        for part in parts { hmac.update(data: part) }
        return Data(hmac.finalize())
    }

    private static func hex(_ data: Data) -> Data {
        Data(data.map { String(format: "%02x", $0) }.joined().utf8)
    }

    /// The first line to send after connecting.
    func hello() -> Data {
        session = nil
        sent = 0
        seen = 0
        nonce = Self.hex(random(8))
        return Data("{\"hi\":\"".utf8) + nonce + Data("\"}".utf8)
    }

    /// Check the pad's reply to `hello()`; return the line to send back.
    func answer(_ line: Data) throws -> Data {
        let parts = line.split(separator: 0x20, omittingEmptySubsequences: true).map { Data($0) }
        guard parts.count == 3, parts[0] == Data("K".utf8), !nonce.isEmpty else {
            throw LinkError("unexpected reply to the key check")
        }
        let both = nonce + Data("|".utf8) + parts[1]
        let proof = Self.hex(Self.mac(key, Data("pad|".utf8), both).prefix(16))
        guard constantTimeEqual(proof, parts[2]) else {
            throw LinkError("the pad does not have this Mac's key")
        }
        session = Self.mac(key, Data("key|".utf8), both)
        sent = 0
        seen = 0
        nonce = Data()
        return Data("{\"ok\":\"".utf8) + Self.hex(Self.mac(key, Data("mac|".utf8), both).prefix(16)) + Data("\"}".utf8)
    }

    /// Add the counter and checksum to a line for the pad.
    func seal(_ body: Data) -> Data? {
        guard let session else { return nil }
        sent += 1
        let count = Data(String(format: "%08x", sent).utf8)
        return body + count + Self.hex(Self.mac(session, Data("h".utf8), count, body).prefix(8))
    }

    /// Hide a short piece of text from other radios; the pad's reveal() undoes it.
    func conceal(_ text: Data) -> String? {
        guard let session else { return nil }
        let nonce = random(8)
        var out = [UInt8](text)
        var start = 0
        while start < out.count {
            let pad = [UInt8](Self.mac(session, Data("d".utf8), nonce, Data([UInt8(start / 32)])))
            for index in start..<min(start + 32, out.count) {
                out[index] ^= pad[index - start]
            }
            start += 32
        }
        return (nonce + Data(out)).base64EncodedString()
    }

    /// The message inside a line from the pad, or nil if it is not genuine.
    func unseal(_ line: Data) -> Data? {
        guard let session, line.count >= 25 else { return nil }
        let line = Data(line)
        let body = line.prefix(line.count - 24)
        let count = line.subdata(in: line.count - 24..<line.count - 16)
        let tag = line.suffix(16)
        guard let text = String(data: count, encoding: .ascii), let number = Int(text, radix: 16) else {
            return nil
        }
        if number <= seen { return nil }            // a replay of an old line
        let good = Self.hex(Self.mac(session, Data("p".utf8), count, Data(body)).prefix(8))
        guard constantTimeEqual(good, Data(tag)) else { return nil }
        seen = number
        return Data(body)
    }

    private func constantTimeEqual(_ a: Data, _ b: Data) -> Bool {
        guard a.count == b.count else { return false }
        var difference: UInt8 = 0
        for (x, y) in zip(a, b) { difference |= x ^ y }
        return difference == 0
    }
}

/// The shared Bluetooth key, kept in the same file the Python helper used so
/// a pad that is already paired keeps working.
enum PadKey {
    static let file = FileManager.default.homeDirectoryForCurrentUser.path + "/.sessionkeys/ble_key"

    static func load(create: Bool = false) -> Data? {
        if let text = try? String(contentsOfFile: file, encoding: .utf8)
            .trimmingCharacters(in: .whitespacesAndNewlines), text.count >= 32 {
            return Data(text.utf8)
        }
        guard create else { return nil }
        var bytes = [UInt8](repeating: 0, count: 32)
        _ = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        let text = bytes.map { String(format: "%02x", $0) }.joined()
        let folder = (file as NSString).deletingLastPathComponent
        try? FileManager.default.createDirectory(atPath: folder, withIntermediateDirectories: true)
        guard FileManager.default.createFile(atPath: file, contents: Data((text + "\n").utf8),
                                             attributes: [.posixPermissions: 0o600]) else { return nil }
        return Data(text.utf8)
    }
}

/// USB when the pad is plugged in, Bluetooth when it is not.
final class AutoTransport: Transport {
    private let usb: UsbTransport
    private let ble: BleTransport
    private var current: Transport?

    init(usb: UsbTransport, ble: BleTransport) {
        self.usb = usb
        self.ble = ble
    }

    var kind: String { current?.kind ?? "auto" }
    var announceSearch: Bool { false }

    func open() throws -> String? {
        if let described = try usb.open() {
            ble.stop()                  // no need to keep scanning
            current = usb
            return described
        }
        if let described = try ble.open() {
            current = ble
            return described
        }
        return nil
    }

    func send(_ line: Data) throws {
        guard let current else { throw LinkError("the link is not up") }
        try current.send(line)
    }

    func conceal(_ text: Data) -> String? { current?.conceal(text) }

    func receive(timeout: Double) throws -> [Data] {
        guard let current else { throw LinkError("the link is not up") }
        return try current.receive(timeout: timeout)
    }

    func close() {
        current?.close()
        current = nil
    }

    func shutDown() {
        usb.close()
        ble.stop()
    }
}
