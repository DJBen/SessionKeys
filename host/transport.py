"""How the Mac helper reaches the pad: USB serial or Bluetooth Low Energy.

Every transport offers the same four calls, so the helper does not care
which one is in use:

    open()            connect; returns a description, or None if the pad is
                      not there yet. Raises OSError when something is wrong.
    send(line)        send one line (bytes, without the newline)
    receive(timeout)  wait up to timeout seconds; returns the complete lines
                      that arrived (bytes, without newlines). Raises OSError
                      when the link has dropped.
    close()           drop the link (open() may be called again)

Uses only the Python standard library. The Bluetooth radio work itself is
done by ble_bridge.py in a separate process; see docs/bluetooth.md.
"""

import glob
import hashlib
import base64
import hmac
import os
import select
import signal
import subprocess
import sys
import termios
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(os.path.expanduser("~"), ".sessionkeys", "ble_key")
CHUNK = 180                 # must match CHUNK in firmware/padlink.py
MAX_LINE = 4096             # longer "lines" from the radio are thrown away


# ------------------------------------------------------------ small pieces

class LineAssembler:
    """Joins pieces that arrive in any sizes back into whole lines."""

    def __init__(self, limit=MAX_LINE):
        self.pending = b""
        self.limit = limit

    def feed(self, data):
        """Add received bytes; return the lines they complete."""
        parts = (self.pending + bytes(data)).split(b"\n")
        self.pending = parts.pop()
        if len(self.pending) > self.limit:      # never a real line: start over
            self.pending = b""
        return [part.rstrip(b"\r") for part in parts if len(part) <= self.limit]

    def clear(self):
        self.pending = b""


def chunks(data, size):
    """Cut data into pieces of at most size bytes."""
    size = max(1, size)
    return [data[start:start + size] for start in range(0, len(data), size)]


def _mac(key, *parts):
    return hmac.new(key, b"".join(parts), hashlib.sha256).digest()


class SecureChannel:
    """The Mac's half of the shared-key check used over Bluetooth.

    Both ends hold the same secret key. On connecting they each prove they
    know it without sending it (hello / answer), and agree on a fresh key
    for this connection. After that every line carries a counter and a
    keyed checksum, so lines cannot be forged, altered or replayed by anyone
    else in radio range. The pad's half is in firmware/padlink.py.
    """

    def __init__(self, key):
        self.key = key
        self.session = None
        self.nonce = b""
        self.sent = self.seen = 0

    def hello(self):
        """The first line to send after connecting."""
        self.session = None
        self.sent = self.seen = 0
        self.nonce = os.urandom(8).hex().encode()
        return b'{"hi":"' + self.nonce + b'"}'

    def answer(self, line):
        """Check the pad's reply to hello(); return the line to send back.

        Raises ValueError if the reply does not prove the pad knows the key.
        """
        parts = line.split()
        if len(parts) != 3 or parts[0] != b"K" or not self.nonce:
            raise ValueError("unexpected reply to the key check")
        nonce = self.nonce + b"|" + parts[1]
        proof = _mac(self.key, b"pad|", nonce)[:16].hex().encode()
        if not hmac.compare_digest(proof, parts[2]):
            raise ValueError("the pad does not have this Mac's key")
        self.session = _mac(self.key, b"key|", nonce)
        self.sent = self.seen = 0
        self.nonce = b""
        return b'{"ok":"' + _mac(self.key, b"mac|", nonce)[:16].hex().encode() + b'"}'

    def seal(self, body):
        """Add the counter and checksum to a line for the pad."""
        self.sent += 1
        count = b"%08x" % self.sent
        return body + count + _mac(self.session, b"h", count, body)[:8].hex().encode()

    def conceal(self, text):
        """Hide a short piece of text from other radios; the pad's reveal() undoes it.

        Lines are otherwise readable by anyone listening, which is fine for
        session titles but not for what the user is typing. The text is mixed
        with a keystream made from this connection's key and a fresh random
        number, then written as base64.
        """
        if self.session is None:
            return None
        nonce = os.urandom(8)
        out = bytearray(text)
        for start in range(0, len(out), 32):
            pad = _mac(self.session, b"d", nonce, bytes((start // 32,)))
            for i in range(start, min(start + 32, len(out))):
                out[i] ^= pad[i - start]
        return base64.b64encode(nonce + bytes(out)).decode()

    def unseal(self, line):
        """The message inside a line from the pad, or None if it is not genuine."""
        if self.session is None or len(line) < 25:
            return None
        body, count, tag = line[:-24], line[-24:-16], line[-16:]
        try:
            number = int(count.decode("ascii"), 16)
        except ValueError:
            return None
        if number <= self.seen:
            return None                         # a replay of an old line
        good = _mac(self.session, b"p", count, body)[:8].hex().encode()
        if not hmac.compare_digest(good, tag):
            return None
        self.seen = number
        return body


def load_key(create=False):
    """The shared Bluetooth key as bytes, or None if there is none yet."""
    try:
        with open(KEY_FILE) as fh:
            text = fh.read().strip()
        if len(text) >= 32:
            return text.encode()
    except OSError:
        pass
    if not create:
        return None
    text = os.urandom(32).hex()
    os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
    fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text + "\n")
    return text.encode()


# --------------------------------------------------------------------- USB

class UsbTransport:
    """The pad's second USB serial channel (set up by firmware/boot.py)."""

    kind = "usb"
    announce_search = True      # log every failed search, as the helper always has

    def __init__(self):
        self.fd = None
        self.lines = LineAssembler()

    @staticmethod
    def find_data_port():
        """The pad shows up as two serial ports; the data channel is the second."""
        ports = sorted(glob.glob("/dev/cu.usbmodem*"))
        return ports[-1] if len(ports) >= 2 else None

    def open(self):
        port = self.find_data_port()
        if port is None:
            return None
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        attrs = termios.tcgetattr(fd)
        attrs[0] = attrs[1] = attrs[3] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        self.fd = fd
        self.lines.clear()
        return port

    def send(self, line):
        os.write(self.fd, line + b"\n")

    def receive(self, timeout):
        if not select.select([self.fd], [], [], timeout)[0]:
            return []
        return self.lines.feed(os.read(self.fd, 256))

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


# --------------------------------------------------------------- Bluetooth

def bridge_python():
    """The Python that has the 'bleak' Bluetooth library installed."""
    chosen = os.environ.get("SESSIONKEYS_BLE_PYTHON")
    if chosen:
        return chosen
    # Built by make_ble_app.sh: runs the same Python, but in a way that lets
    # macOS ask for Bluetooth permission when the helper starts at login.
    launcher = os.path.expanduser("~/.sessionkeys/SessionKeys Bluetooth.app"
                                  "/Contents/MacOS/sessionkeys-bluetooth")
    if os.access(launcher, os.X_OK):
        return launcher
    venv = os.path.join(os.path.dirname(HERE), ".venv", "bin", "python3")
    return venv if os.path.exists(venv) else sys.executable


class BleTransport:
    """Bluetooth Low Energy, through the ble_bridge.py helper process.

    The bridge does the scanning, connecting, packet splitting and joining.
    It is a separate process so that the helper itself stays free of extra
    libraries, and so that a Bluetooth problem (including macOS refusing
    permission, which kills the process that asked) cannot take the helper
    and its USB link down with it.

    Lines exchanged with the bridge start with one letter:
        to the bridge:    D<line> send to the pad      R  hang up and rescan
        from the bridge:  D<line> came from the pad    U<text> connected
                          X<text> disconnected         L<text> a note for the log
    """

    kind = "ble"
    announce_search = False     # being out of range is normal; do not fill the log
    BRIDGE_SILENT = 45          # seconds without a word before the bridge is restarted
    REFIND_WAIT = 20            # seconds to look again after a drop before a fresh bridge
    RESTART_WAIT = 30           # seconds to wait after the bridge has failed

    def __init__(self, key, log=print, command=None):
        self.channel = SecureChannel(key)
        self.log = log
        self.command = command or [bridge_python(), "-u", os.path.join(HERE, "ble_bridge.py")]
        self.process = None
        self.up = False             # the radio link is connected
        self.ready = False          # ... and the key check has passed
        self.lines = LineAssembler()
        self.events = []
        self.heard = 0.0
        self.not_before = 0.0
        self.dropped_at = 0.0       # when a working link was last hung up

    # -- the bridge process
    def _start_bridge(self):
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, bufsize=0)
        os.set_blocking(self.process.stdout.fileno(), False)
        self.lines.clear()
        self.events = []
        self.up = self.ready = False
        self.heard = time.time()

    def _bridge_gone(self):
        """Clean up after the bridge has exited; returns the reason as text."""
        try:
            code = self.process.wait(timeout=2)     # its output closed; it is exiting
        except subprocess.TimeoutExpired:
            self.process.kill()
            code = self.process.wait()
        self._close_pipes(self.process)
        self.process = None
        self.up = self.ready = False
        self.not_before = time.time() + self.RESTART_WAIT
        if code == -signal.SIGABRT:
            return ("macOS stopped the Bluetooth bridge (signal 6). The program running "
                    "the helper is not allowed to use Bluetooth: see 'Permission' in "
                    "docs/bluetooth.md")
        if code == 3:
            return ("the 'bleak' library is missing from %s: see docs/bluetooth.md"
                    % self.command[0])
        return "the Bluetooth bridge stopped (exit code %s)" % code

    def stop(self):
        """Shut the bridge down completely."""
        process, self.process = self.process, None
        self.up = self.ready = False
        if process:
            self._close_pipes(process)      # the bridge exits when its input closes
            try:
                process.terminate()
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait()

    @staticmethod
    def _close_pipes(process):
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:
                pass

    def _tell(self, text):
        try:
            self.process.stdin.write(text + b"\n")
        except (OSError, ValueError, AttributeError) as error:
            raise OSError("cannot reach the Bluetooth bridge: %s" % error)

    def _pump(self, timeout):
        """Collect what the bridge has printed, waiting up to timeout seconds."""
        if self.process is None:
            raise OSError("the Bluetooth bridge is not running")
        fd = self.process.stdout.fileno()
        if select.select([fd], [], [], timeout)[0]:
            try:
                data = os.read(fd, 4096)
            except BlockingIOError:
                data = None
            if data == b"":
                raise OSError(self._bridge_gone())
            if data:
                self.heard = time.time()
                self.events.extend(self.lines.feed(data))
        elif self.process.poll() is not None:
            raise OSError(self._bridge_gone())

    def _next_event(self):
        """Handle bridge notes; return the next ('D' or 'U', text) or None."""
        while self.events:
            event = self.events.pop(0)
            kind, text = event[:1], event[1:]
            if kind == b"L":
                self.log("bluetooth:", text.decode("utf-8", "replace"))
            elif kind == b"X":
                was_up = self.up
                self.up = self.ready = False
                if was_up:
                    raise OSError("bluetooth link dropped: " + text.decode("utf-8", "replace"))
            elif kind == b"U":
                self.up = True
                return "U", text
            elif kind == b"D" and self.up:
                return "D", text
        return None

    def _wait_for(self, wanted, seconds, prefix=b""):
        """The text of the next 'U' or 'D' event that matches, or None in time."""
        deadline = time.time() + seconds
        while True:
            event = self._next_event()
            if event is None:
                if time.time() >= deadline:
                    return None
                self._pump(0.5)
            elif event[0] == wanted and event[1].startswith(prefix):
                return event[1]

    # -- the transport interface
    def open(self):
        now = time.time()
        if self.process is None:
            if now < self.not_before:
                time.sleep(1)
                return None
            self._start_bridge()
        elif now - self.heard > self.BRIDGE_SILENT:
            self.log("bluetooth: the bridge has gone quiet, restarting it")
            self.stop()
            return None
        elif self.dropped_at and now - self.dropped_at > self.REFIND_WAIT:
            # Seen in use: after a dropped link the same bridge could not find
            # the pad again for minutes, while a fresh one found it at once.
            self.log("bluetooth: pad not found again after a drop, restarting the bridge")
            self.dropped_at = 0.0
            self.stop()
            return None
        # Wait a few seconds for the bridge to report a radio connection.
        described = self._wait_for("U", 5)
        if described is None:
            return None
        # Connected by radio. Now each side proves it knows the key.
        try:
            self._tell(b"D" + self.channel.hello())
            reply = self._wait_for("D", 4, b"K ")
            if reply is None:
                raise ValueError("no answer to the key check")
            self._tell(b"D" + self.channel.answer(reply))
        except ValueError as error:
            self.close()
            raise OSError("bluetooth: %s (is SESSIONKEYS_BLE_KEY in the pad's "
                          "settings.toml the key from --ble-key?)" % error)
        described = described.decode("utf-8", "replace")
        self.ready = True
        self.dropped_at = 0.0
        return "bluetooth, " + described

    def send(self, line):
        if not self.ready:
            raise OSError("bluetooth link is not up")
        self._tell(b"D" + self.channel.seal(line))

    def conceal(self, text):
        return self.channel.conceal(text) if self.ready else None

    def receive(self, timeout):
        if not self.ready:
            raise OSError("bluetooth link is not up")
        self._pump(timeout)
        lines = []
        event = self._next_event()
        while event:
            if event[0] == "D":
                body = self.channel.unseal(event[1])
                if body is not None:
                    lines.append(body)
            event = self._next_event()
        return lines

    def close(self):
        """Hang up; the bridge stays running and looks for the pad again."""
        was_up = self.up
        self.up = self.ready = False
        self.events = []
        if self.process and was_up:
            self.dropped_at = self.dropped_at or time.time()
            try:
                self._tell(b"R")
            except OSError:
                pass


class AutoTransport:
    """USB when the pad is plugged in, Bluetooth when it is not."""

    def __init__(self, usb, ble):
        self.usb, self.ble = usb, ble
        self.current = None

    @property
    def kind(self):
        return self.current.kind if self.current else "auto"

    announce_search = False

    def open(self):
        described = self.usb.open()
        if described:
            self.ble.stop()             # no need to keep scanning
            self.current = self.usb
            return described
        described = self.ble.open()
        if described:
            self.current = self.ble
        return described

    def send(self, line):
        self.current.send(line)

    def conceal(self, text):
        hide = getattr(self.current, "conceal", None)
        return hide(text) if hide else None

    def receive(self, timeout):
        return self.current.receive(timeout)

    def close(self):
        if self.current:
            self.current.close()
        self.current = None


def make_transport(mode, log=print):
    """mode is 'usb', 'ble' or 'auto'."""
    if mode == "usb":
        return UsbTransport()
    key = load_key()
    if key is None:
        raise SystemExit("No Bluetooth key yet. Run:  python3 host/sessionkeys.py --ble-key")
    ble = BleTransport(key, log=log)
    return ble if mode == "ble" else AutoTransport(UsbTransport(), ble)
