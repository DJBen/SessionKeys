# The pad's link to the Mac helper: USB serial, or Bluetooth Low Energy.
#
# USB is the second serial channel that boot.py turns on, exactly as before.
# Bluetooth is off unless settings.toml on the pad holds a shared key:
#
#     SESSIONKEYS_BLE_KEY = "...64 characters printed by the Mac helper..."
#
# With a key, the pad advertises a Nordic UART Service (the usual "serial
# port over Bluetooth"). Nothing a Bluetooth device sends is believed until
# it has proved it knows the key, and from then on every line in both
# directions carries a counter and a keyed checksum (HMAC-SHA256), so a
# stranger in radio range can neither press the pad's buttons nor change
# what it shows. While such a Mac is connected the pad talks to it and
# ignores USB; otherwise USB works as it always has.
#
# This talks to the built-in _bleio module directly. The adafruit_ble
# library would do the same job but costs far more memory than this board
# has to spare. Comments are used instead of docstrings for the same reason.
# See docs/bluetooth.md.

import json
import os
import time

import usb_cdc

try:
    import supervisor
except ImportError:
    supervisor = None

NUS = "6E40000%d-B5A3-F393-E0A9-E50E24DCCA9E"   # 1 service, 2 Mac->pad, 3 pad->Mac
# Advertising packet: flags, the service's UUID, and the short name "SessKeys".
ADVERT = (b"\x02\x01\x06"
          b"\x11\x07\x9e\xca\xdc\x24\x0e\xe5\xa9\xe0\x93\xf3\xa3\xb5\x01\x00\x40\x6e"
          b"\x09\x08SessKeys")
CHUNK = 180          # most bytes in one Bluetooth packet, in either direction
RX_BUFFER = 2048     # bytes from the Mac that can wait while the screen redraws
BACKLOG = 3000       # more unread bytes than this are thrown away (as before)
PROVE_WITHIN = 5.0   # seconds a new connection has to prove it knows the key

hashlib = None       # imported only when Bluetooth is switched on


def _hex(data):
    return "".join("%02x" % b for b in data)


class _Mac:
    # HMAC-SHA256, written out by hand because the board has hashlib but
    # no hmac module.
    def __init__(self, key):
        if len(key) > 64:
            key = hashlib.new("sha256", key).digest()
        key = key + bytes(64 - len(key))
        self.inner = bytes(b ^ 0x36 for b in key)
        self.outer = bytes(b ^ 0x5C for b in key)

    def digest(self, *parts):
        inner = hashlib.new("sha256", self.inner)
        for part in parts:
            inner.update(part)
        outer = hashlib.new("sha256", self.outer)
        outer.update(inner.digest())
        return outer.digest()


def _drain(port, pending):
    # Returns (complete lines, unfinished rest) from a serial-like port.
    waiting = port.in_waiting if port else 0
    if not waiting:
        return (), pending
    if waiting > BACKLOG or len(pending) > BACKLOG:
        # A backlog built up (for example while starting). Memory is too
        # tight to hold it, and the Mac repeats the latest state every 2 s.
        port.reset_input_buffer()
        return (), b""
    data = port.read(waiting)
    if not data:
        return (), pending
    lines = (pending + data).split(b"\n")
    return lines[:-1], lines[-1]


class Link:
    def __init__(self, key="", name="SessionKeys"):
        self.usb = usb_cdc.data
        if self.usb:
            self.usb.timeout = 0
        self.ble = False            # True while a Mac that knows the key is connected
        self._usb_pending = b""
        self._adapter = None
        if key:
            try:
                self._start_bluetooth(key, name)
            except Exception as error:      # includes MemoryError: stay on USB
                print("bluetooth off:", error)
                self._adapter = None

    # ---- shared ------------------------------------------------------------
    def send(self, line):
        if self.ble:
            try:
                self._sent += 1
                count = "%08x" % self._sent
                tag = self._session.digest(b"p", count.encode(), line.encode())
                self._notify((line + count + _hex(tag[:8]) + "\n").encode())
            except Exception as error:
                print("bluetooth:", error)
                self._drop()
        elif self.usb and (supervisor is None or supervisor.runtime.usb_connected):
            # Without a computer on the cable (battery power) there is nobody
            # to read this, and a full USB buffer would stall the pad.
            self.usb.write(line.encode() + b"\n")

    def read_lines(self):
        # Complete lines from the Mac, oldest first; only the newest two.
        if self._adapter:
            lines = self._bluetooth_lines()
            if self.ble:
                if self.usb and self.usb.in_waiting:
                    self.usb.reset_input_buffer()
                return lines
        lines, self._usb_pending = _drain(self.usb, self._usb_pending)
        return lines[-2:]

    def reveal(self, blob):
        # Undo the Mac's conceal(): text it hid from other radios ("dx").
        if not self.ble:
            return ""
        try:
            import binascii
            data = binascii.a2b_base64(blob)
            out = bytearray(data[8:])
            for start in range(0, len(out), 32):
                pad = self._session.digest(b"d", data[:8], bytes((start // 32,)))
                for i in range(start, min(start + 32, len(out))):
                    out[i] ^= pad[i - start]
            return str(out, "utf-8")
        except Exception as error:
            print("bluetooth:", error)
            return ""

    # ---- Bluetooth -----------------------------------------------------------
    def _start_bluetooth(self, key, name):
        global hashlib
        import _bleio
        import hashlib

        self._key = _Mac(key.encode())
        adapter = _bleio.adapter
        if not adapter.enabled:
            adapter.enabled = True
        adapter.name = name
        service = _bleio.Service(_bleio.UUID(NUS % 1))
        kind = _bleio.Characteristic
        level = _bleio.Attribute
        rx = kind.add_to_service(
            service, _bleio.UUID(NUS % 2),
            properties=kind.WRITE | kind.WRITE_NO_RESPONSE,
            read_perm=level.NO_ACCESS, write_perm=level.OPEN, max_length=CHUNK)
        # read_perm must stay OPEN here: CircuitPython uses it to decide who
        # may switch notifications on.
        self._tx = kind.add_to_service(
            service, _bleio.UUID(NUS % 3), properties=kind.NOTIFY,
            read_perm=level.OPEN, write_perm=level.NO_ACCESS, max_length=CHUNK)
        self._rx = _bleio.CharacteristicBuffer(rx, timeout=0, buffer_size=RX_BUFFER)
        self._service = service         # keep it alive
        self._conn = None
        self._session = None
        self._nonce = None
        self._pending = b""
        self._sent = self._seen = 0
        self._deadline = self._retry = 0.0
        self._adapter = adapter

    def _forget(self):
        # Forget everything about the current Bluetooth connection.
        conn, self._conn = self._conn, None
        self.ble = False
        self._session = self._nonce = None
        self._pending = b""
        self._sent = self._seen = 0
        return conn

    def _drop(self):
        # Forget the current Bluetooth connection and hang up if it is open.
        conn = self._forget()
        if conn:
            try:
                conn.disconnect()
            except Exception:
                pass

    def _notify(self, data):
        size = min(CHUNK, self._conn.max_packet_length)
        for start in range(0, len(data), size):
            self._tx.value = data[start:start + size]

    def _bluetooth_lines(self):
        adapter = self._adapter
        try:
            if not adapter.connected:
                if self._conn is not None:
                    print("bluetooth: disconnected")
                    self._forget()
                    self._rx.reset_input_buffer()
                if not adapter.advertising:
                    now = time.monotonic()
                    if now >= self._retry:
                        self._retry = now + 2
                        adapter.stop_advertising()      # clears the last run's state
                        adapter.start_advertising(ADVERT)
                return ()
            conn = adapter.connections[0]
            if conn is not self._conn:
                # Someone new. (Also true if one device left and another came
                # while the screen was busy.) What it has already sent stays
                # in the buffer: the Mac starts its key check at once.
                self._forget()
                self._conn = conn
                self._deadline = time.monotonic() + PROVE_WITHIN
            elif not self.ble and time.monotonic() > self._deadline:
                print("bluetooth: no key from that device, hanging up")
                self._drop()
                return ()
            lines, self._pending = _drain(self._rx, self._pending)
            if not lines:
                return ()
            good = []
            for line in lines:
                body = self._accept(line)
                if body is not None:
                    good.append(body)
            return good[-2:]
        except Exception as error:      # the radio must never stop the pad
            print("bluetooth:", error)
            self._drop()
            return ()

    def _accept(self, line):
        # Returns the message inside a line, or None if it is not to be used.
        if self.ble:
            # message + 8 hex digits of counter + 16 hex digits of checksum
            if len(line) < 25:
                return None
            body, count, tag = line[:-24], line[-24:-16], line[-16:]
            try:
                number = int(str(count, "ascii"), 16)
            except ValueError:
                return None
            if number <= self._seen:
                return None                 # a replay of an old line
            if _hex(self._session.digest(b"h", count, body)[:8]).encode() != tag:
                return None
            self._seen = number
            return body

        # Not trusted yet: only the two short steps of the key check are
        # accepted, and nothing long is even looked at.
        if len(line) > 80:
            return None
        try:
            message = json.loads(line)
        except ValueError:
            return None
        if not isinstance(message, dict):
            return None
        if "hi" in message:
            nonce = (str(message["hi"])[:32] + "|" + _hex(os.urandom(8))).encode()
            self._nonce = nonce
            proof = _hex(self._key.digest(b"pad|", nonce)[:16])
            self._notify(("K %s %s\n" % (str(nonce, "ascii").split("|")[1], proof)).encode())
        elif "ok" in message and self._nonce:
            nonce, self._nonce = self._nonce, None
            if message["ok"] == _hex(self._key.digest(b"mac|", nonce)[:16]):
                self._session = _Mac(self._key.digest(b"key|", nonce))
                self._sent = self._seen = 0
                self.ble = True
                print("bluetooth: Mac connected, interval",
                      self._conn.connection_interval, "ms, packet",
                      self._conn.max_packet_length, "bytes")
            else:
                print("bluetooth: wrong key, hanging up")
                self._drop()
        return None
