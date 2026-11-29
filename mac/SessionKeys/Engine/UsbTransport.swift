import Darwin
import Foundation

/// The pad's second USB serial channel (set up by `firmware/boot.py`).
final class UsbTransport: Transport {
    let kind = "usb"
    let announceSearch = true
    private var fd: Int32 = -1
    private var lines = LineAssembler()

    /// The pad shows up as two serial ports; the data channel is the second.
    static func findDataPort() -> String? {
        let names = ((try? FileManager.default.contentsOfDirectory(atPath: "/dev")) ?? [])
            .filter { $0.hasPrefix("cu.usbmodem") }.sorted()
        return names.count >= 2 ? "/dev/" + names[names.count - 1] : nil
    }

    static var plugged: Bool { findDataPort() != nil }

    func open() throws -> String? {
        guard let port = Self.findDataPort() else { return nil }
        let descriptor = Darwin.open(port, O_RDWR | O_NOCTTY | O_NONBLOCK)
        guard descriptor >= 0 else {
            throw LinkError("cannot open \(port): \(String(cString: strerror(errno)))")
        }
        var attributes = termios()
        guard tcgetattr(descriptor, &attributes) == 0 else {
            Darwin.close(descriptor)
            throw LinkError("cannot set up \(port): \(String(cString: strerror(errno)))")
        }
        attributes.c_iflag = 0
        attributes.c_oflag = 0
        attributes.c_lflag = 0
        attributes.c_cflag = tcflag_t(CS8 | CREAD | CLOCAL)
        tcsetattr(descriptor, TCSANOW, &attributes)
        fd = descriptor
        lines.clear()
        return port
    }

    func send(_ line: Data) throws {
        guard fd >= 0 else { throw LinkError("the USB link is not open") }
        var data = line
        data.append(0x0A)
        let written = data.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
        if written < 0 {
            throw LinkError("USB write failed: \(String(cString: strerror(errno)))")
        }
    }

    func receive(timeout: Double) throws -> [Data] {
        guard fd >= 0 else { throw LinkError("the USB link is not open") }
        var descriptor = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
        let ready = poll(&descriptor, 1, Int32(timeout * 1000))
        if ready < 0 {
            if errno == EINTR { return [] }
            throw LinkError("USB wait failed: \(String(cString: strerror(errno)))")
        }
        if ready == 0 { return [] }
        if descriptor.revents & Int16(POLLHUP | POLLERR | POLLNVAL) != 0 && descriptor.revents & Int16(POLLIN) == 0 {
            throw LinkError("the pad was unplugged")
        }
        var buffer = [UInt8](repeating: 0, count: 256)
        let count = read(fd, &buffer, buffer.count)
        if count < 0 {
            if errno == EAGAIN || errno == EINTR { return [] }
            throw LinkError("USB read failed: \(String(cString: strerror(errno)))")
        }
        if count == 0 { throw LinkError("the pad was unplugged") }
        return lines.feed(Data(buffer[0..<count]))
    }

    func close() {
        if fd >= 0 {
            Darwin.close(fd)
            fd = -1
        }
    }
}
