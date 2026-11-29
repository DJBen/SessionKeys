import CoreBluetooth
import Foundation

/// Bluetooth Low Energy, straight through CoreBluetooth.
///
/// The pad advertises a Nordic UART Service (the usual "serial port over
/// Bluetooth"). The same lines of text travel over it as over USB, each one
/// wrapped by `SecureChannel` after both ends have proved they hold the key.
///
/// The radio work happens on a private queue; the engine's thread calls
/// `open`, `send`, `receive` and `close` and waits on a condition for events.
final class BleTransport: NSObject, Transport, CBCentralManagerDelegate, CBPeripheralDelegate {
    let kind = "ble"
    let announceSearch = false      // being out of range is normal; do not fill the log

    static let service = CBUUID(string: "6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
    static let toPadID = CBUUID(string: "6E400002-B5A3-F393-E0A9-E50E24DCCA9E")
    static let fromPadID = CBUUID(string: "6E400003-B5A3-F393-E0A9-E50E24DCCA9E")
    static let names: Set<String> = ["SessKeys", "SessionKeys"]     // advertised (short) and full name
    static let connectSeconds = 15.0
    static let writeSeconds = 5.0
    static let refindWait = 20.0    // seconds to look again after a drop before a fresh radio object

    /// macOS asks for Bluetooth permission the first time a radio object is
    /// made. Until the user has reached that step, the app does not make one.
    static var mayAsk: Bool {
        get { UserDefaults.standard.bool(forKey: "bluetoothAsked") }
        set { UserDefaults.standard.set(newValue, forKey: "bluetoothAsked") }
    }

    private enum Event {
        case up(String)
        case down(String)
        case line(Data)
    }

    private let log: (String) -> Void
    private let queue = DispatchQueue(label: "sessionkeys.bluetooth")
    private let condition = NSCondition()
    private var events: [Event] = []            // guarded by `condition`

    // Touched only on `queue`.
    private var central: CBCentralManager?
    private var peripheral: CBPeripheral?
    private var toPad: CBCharacteristic?
    private var joiner = LineAssembler()
    private var pieces: [Data] = []
    private var writing = false
    private var writeToken = 0
    private var stopped = true
    private var searching = false
    private var lastTrouble = ""
    private var hungUpBecause: String?
    private var signal: [Int] = []          // recent signal strength readings, in dBm

    // Touched only on the engine's thread.
    private var channel: SecureChannel?
    private var up = false          // the radio link is connected
    private var ready = false       // ... and the key check has passed
    private var droppedAt = 0.0     // when a working link was last hung up

    init(log: @escaping (String) -> Void) {
        self.log = log
    }

    // MARK: Events

    private func emit(_ event: Event) {
        condition.lock()
        events.append(event)
        condition.signal()
        condition.unlock()
    }

    /// Wait up to `timeout` seconds for something to arrive.
    private func pump(_ timeout: Double) {
        condition.lock()
        if events.isEmpty { condition.wait(until: Date().addingTimeInterval(timeout)) }
        condition.unlock()
    }

    private enum Wanted { case up, line }

    /// The next link-up or line event, or nil when there is none waiting.
    private func nextEvent() throws -> (Wanted, Data)? {
        while true {
            condition.lock()
            let event = events.isEmpty ? nil : events.removeFirst()
            condition.unlock()
            guard let event else { return nil }
            switch event {
            case .down(let reason):
                let wasUp = up
                up = false
                ready = false
                if wasUp { throw LinkError("bluetooth link dropped: " + reason) }
            case .up(let described):
                up = true
                return (.up, Data(described.utf8))
            case .line(let data):
                if up { return (.line, data) }
            }
        }
    }

    private func waitFor(_ wanted: Wanted, seconds: Double, prefix: String = "") throws -> Data? {
        let deadline = Date().addingTimeInterval(seconds)
        let prefix = Data(prefix.utf8)
        while true {
            if let event = try nextEvent() {
                if event.0 == wanted && event.1.starts(with: prefix) { return event.1 }
            } else if Date() >= deadline {
                return nil
            } else {
                pump(0.5)
            }
        }
    }

    // MARK: The transport interface

    func open() throws -> String? {
        guard let key = PadKey.load() else { return nil }       // not paired yet
        let authorization = CBManager.authorization
        if authorization == .notDetermined && !Self.mayAsk { return nil }
        if authorization == .denied || authorization == .restricted {
            note("this app is not allowed to use Bluetooth: turn it on under Privacy & Security > Bluetooth")
            return nil
        }
        let now = Date().timeIntervalSince1970
        if droppedAt > 0 && now - droppedAt > Self.refindWait {
            // Seen in use: after a dropped link the same radio object could not
            // find the pad again for minutes, while a fresh one found it at once.
            log("bluetooth: pad not found again after a drop, starting the radio afresh")
            droppedAt = 0
            queue.sync { self.tearDown(forgetCentral: true) }
        }
        queue.sync {
            self.stopped = false
            if self.central == nil {
                self.central = CBCentralManager(delegate: self, queue: self.queue)
            } else {
                self.startScan()
            }
        }
        // Wait a moment for the radio to report a connection.
        guard let described = try waitFor(.up, seconds: 1.5) else { return nil }
        // Connected by radio. Now each side proves it knows the key.
        let channel = SecureChannel(key: key)
        self.channel = channel
        do {
            tell(channel.hello())
            guard let reply = try waitFor(.line, seconds: 4, prefix: "K ") else {
                throw LinkError("no answer to the key check")
            }
            tell(try channel.answer(reply))
        } catch let error as LinkError {
            close()
            if error.description.hasPrefix("bluetooth link dropped") { throw error }
            throw LinkError("bluetooth: \(error.description) (pair the pad again from Settings)")
        }
        ready = true
        droppedAt = 0
        return "bluetooth, " + (String(data: described, encoding: .utf8) ?? "pad")
    }

    func send(_ line: Data) throws {
        guard ready, let sealed = channel?.seal(line) else { throw LinkError("bluetooth link is not up") }
        tell(sealed)
    }

    func conceal(_ text: Data) -> String? {
        ready ? channel?.conceal(text) : nil
    }

    func receive(timeout: Double) throws -> [Data] {
        guard ready else { throw LinkError("bluetooth link is not up") }
        pump(timeout)
        var lines: [Data] = []
        while let event = try nextEvent() {
            if event.0 == .line, let body = channel?.unseal(event.1) { lines.append(body) }
        }
        return lines
    }

    /// Hang up; the radio keeps looking for the pad.
    func close() {
        let wasUp = up
        up = false
        ready = false
        condition.lock()
        events.removeAll()
        condition.unlock()
        if wasUp && droppedAt == 0 { droppedAt = Date().timeIntervalSince1970 }
        queue.async { self.hangUp() }
    }

    /// Stop scanning and hang up, until `open()` is called again.
    func stop() {
        up = false
        ready = false
        queue.async {
            self.stopped = true
            self.tearDown(forgetCentral: false)
        }
    }

    // MARK: Radio work (on `queue`)

    private func note(_ trouble: String) {
        if trouble != lastTrouble {         // say it once, not every few seconds
            lastTrouble = trouble
            log("bluetooth: " + trouble)
        }
    }

    private func tell(_ line: Data) {
        queue.async {
            guard let peripheral = self.peripheral, self.toPad != nil else { return }
            var data = line
            data.append(0x0A)
            self.pieces.append(contentsOf: chunks(data, size: self.packetSize(peripheral)))
            if !self.writing { self.writeNext() }
        }
    }

    /// The most bytes one packet can carry, as agreed with the pad (the
    /// "MTU"). It can still grow shortly after connecting, so ask each time.
    private func packetSize(_ peripheral: CBPeripheral) -> Int {
        max(20, min(Link.chunk, peripheral.maximumWriteValueLength(for: .withoutResponse)))
    }

    /// Each piece is acknowledged by the pad before the next is sent, so
    /// nothing is lost and a dead link is noticed at once.
    private func writeNext() {
        guard let peripheral, let toPad, !pieces.isEmpty else {
            writing = false
            return
        }
        writing = true
        writeToken += 1
        let token = writeToken
        peripheral.writeValue(pieces.removeFirst(), for: toPad, type: .withResponse)
        queue.asyncAfter(deadline: .now() + Self.writeSeconds) {
            if self.writing && self.writeToken == token {
                self.hungUpBecause = "the pad did not acknowledge a packet in \(Int(Self.writeSeconds)) s"
                self.hangUp()
            }
        }
    }

    private func startScan() {
        guard let central, central.state == .poweredOn, !stopped, peripheral == nil else { return }
        if !central.isScanning {
            if !searching {
                log("bluetooth: looking for the pad")
                searching = true
            }
            central.scanForPeripherals(withServices: [Self.service])
        }
    }

    private func hangUp() {
        if let peripheral, let central {
            central.cancelPeripheralConnection(peripheral)
        }
    }

    private func tearDown(forgetCentral: Bool) {
        central?.stopScan()
        hangUp()
        forget()
        if forgetCentral {
            central?.delegate = nil
            central = nil
        }
    }

    private func forget() {
        peripheral?.delegate = nil
        peripheral = nil
        toPad = nil
        pieces = []
        writing = false
        writeToken += 1
        hungUpBecause = nil
        signal = []
        joiner.clear()
    }

    private func dropped(_ reason: String) {
        guard peripheral != nil else { return }
        forget()
        emit(.down(reason))
        queue.asyncAfter(deadline: .now() + 1) { self.startScan() }
    }

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        switch central.state {
        case .poweredOn:
            lastTrouble = ""
            startScan()
        case .poweredOff:
            note("Bluetooth is switched off on this Mac")
            dropped("Bluetooth was switched off")
        case .unauthorized:
            note("this app is not allowed to use Bluetooth: turn it on under Privacy & Security > Bluetooth")
        case .unsupported:
            note("this Mac has no Bluetooth Low Energy")
        default:
            break
        }
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
                        advertisementData: [String: Any], rssi RSSI: NSNumber) {
        guard self.peripheral == nil, !stopped else { return }
        let name = advertisementData[CBAdvertisementDataLocalNameKey] as? String ?? peripheral.name ?? ""
        guard Self.names.contains(name) else { return }
        central.stopScan()
        searching = false
        self.peripheral = peripheral
        peripheral.delegate = self
        central.connect(peripheral)
        queue.asyncAfter(deadline: .now() + Self.connectSeconds) {
            if self.peripheral === peripheral && self.toPad == nil {
                central.cancelPeripheralConnection(peripheral)
                self.dropped("could not connect")
            }
        }
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        peripheral.discoverServices([Self.service])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        if peripheral === self.peripheral { dropped("could not connect") }
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral, error: Error?) {
        guard peripheral === self.peripheral else { return }
        // Say who hung up, and why: it is the only clue when a link keeps dropping.
        let reason: String
        if let mine = hungUpBecause {
            reason = "this Mac hung up: " + mine
        } else if let error = error as NSError? {
            let strength = signal.isEmpty ? "unknown" : signal.map(String.init).joined(separator: " ")
            reason = "the pad went away (\(error.domain) \(error.code): \(error.localizedDescription)"
                + " Signal before the drop: \(strength) dBm)"
        } else {
            reason = "the pad went away"
        }
        hungUpBecause = nil
        dropped(reason)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard let service = peripheral.services?.first(where: { $0.uuid == Self.service }) else {
            central?.cancelPeripheralConnection(peripheral)
            return
        }
        peripheral.discoverCharacteristics([Self.toPadID, Self.fromPadID], for: service)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        let found = service.characteristics ?? []
        guard let toPad = found.first(where: { $0.uuid == Self.toPadID }),
              let fromPad = found.first(where: { $0.uuid == Self.fromPadID }) else {
            log("bluetooth: the pad does not offer the expected service")
            central?.cancelPeripheralConnection(peripheral)
            return
        }
        self.toPad = toPad
        peripheral.setNotifyValue(true, for: fromPad)
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic,
                    error: Error?) {
        guard characteristic.uuid == Self.fromPadID else { return }
        if error != nil {
            central?.cancelPeripheralConnection(peripheral)
            return
        }
        emit(.up("\(peripheral.name ?? "pad"), \(packetSize(peripheral)) bytes per packet"))
        measureSignal(peripheral)
    }

    /// Read the signal strength every two seconds while connected, and keep
    /// the last few readings: they tell a weak radio link from a fault.
    private func measureSignal(_ peripheral: CBPeripheral) {
        guard peripheral === self.peripheral, toPad != nil else { return }
        peripheral.readRSSI()
        queue.asyncAfter(deadline: .now() + 2) { self.measureSignal(peripheral) }
    }

    func peripheral(_ peripheral: CBPeripheral, didReadRSSI RSSI: NSNumber, error: Error?) {
        guard peripheral === self.peripheral, error == nil else { return }
        signal.append(RSSI.intValue)
        if signal.count > 6 { signal.removeFirst() }
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: Error?) {
        guard characteristic.uuid == Self.fromPadID, let data = characteristic.value else { return }
        for line in joiner.feed(data) { emit(.line(line)) }
    }

    func peripheral(_ peripheral: CBPeripheral, didWriteValueFor characteristic: CBCharacteristic, error: Error?) {
        if let error {
            hungUpBecause = "a packet was refused (\(error.localizedDescription))"
            hangUp()
            return
        }
        writeNext()
    }
}
