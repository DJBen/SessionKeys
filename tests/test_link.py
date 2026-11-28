#!/usr/bin/env python3
"""Checks of the link code that need no pad and no radio.

    python3 tests/test_link.py

The pad's link code (firmware/padlink.py) runs here on the Mac against
stand-ins for the CircuitPython modules it uses (tests/fakes). These tests
prove the logic: line splitting and joining, the key check, forged and
replayed lines, falling back to USB, reconnecting. They cannot prove that
the real radio, the real board or macOS behave as the stand-ins do.
"""

import hashlib
import hmac
import base64
import json
import os
import random
import signal
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKES = os.path.join(ROOT, "tests", "fakes")
sys.path[:0] = [FAKES, os.path.join(ROOT, "firmware"), os.path.join(ROOT, "host")]

import _bleio  # noqa: E402  (the stand-in)
import supervisor  # noqa: E402
import usb_cdc  # noqa: E402
import padlink  # noqa: E402
import transport  # noqa: E402

KEY = "k" * 64
TO_PAD = padlink.NUS % 2


class Mac:
    """Plays the Mac over the stand-in radio, using the helper's real key check."""

    def __init__(self, key=KEY, packet=20):
        self.channel = transport.SecureChannel(key.encode())
        self.joiner = transport.LineAssembler()
        self.lines = []
        self.packet = packet

    def connect(self):
        _bleio.adapter.sim_connect(lambda data: self.lines.extend(self.joiner.feed(data)),
                                   self.packet)
        _bleio.adapter.sim_subscribe()

    def write(self, line):
        for piece in transport.chunks(line + b"\n", self.packet):
            _bleio.adapter.sim_write(TO_PAD, piece)

    def handshake(self, link):
        self.connect()
        link.read_lines()                       # the pad notices the connection
        self.write(self.channel.hello())
        link.read_lines()
        self.write(self.channel.answer(self.lines.pop(0)))
        link.read_lines()


class PadLinkCase(unittest.TestCase):
    def setUp(self):
        _bleio.adapter.reset()
        usb_cdc.data.__init__()
        supervisor.runtime.usb_connected = True
        self.clock = 1000.0
        self._monotonic = padlink.time.monotonic
        padlink.time.monotonic = lambda: self.clock

    def tearDown(self):
        padlink.time.monotonic = self._monotonic

    def link(self, key=KEY):
        link = padlink.Link(key)
        link.read_lines()                       # starts advertising
        return link


class UsbOnly(PadLinkCase):
    def test_no_key_means_no_bluetooth_at_all(self):
        link = self.link(key="")
        self.assertFalse(_bleio.adapter.enabled)
        self.assertFalse(_bleio.adapter.advertising)
        self.assertEqual(_bleio.adapter.services, [])
        link.send("J")
        self.assertEqual(usb_cdc.data.written, b"J\n")

    def test_usb_lines_newest_two_and_split_reads(self):
        link = self.link(key="")
        usb_cdc.data.incoming = b'{"a":1}\n{"a":2}\n{"a":3}\n{"a"'
        self.assertEqual(list(link.read_lines()), [b'{"a":2}', b'{"a":3}'])
        self.assertEqual(list(link.read_lines()), [])
        usb_cdc.data.incoming = b':4}\n'
        self.assertEqual(list(link.read_lines()), [b'{"a":4}'])

    def test_usb_backlog_is_thrown_away(self):
        link = self.link(key="")
        usb_cdc.data.incoming = b"x" * 3001 + b"\n"
        self.assertEqual(list(link.read_lines()), [])
        self.assertEqual(usb_cdc.data.in_waiting, 0)

    def test_no_usb_write_on_battery(self):
        link = self.link(key="")
        supervisor.runtime.usb_connected = False
        link.send("H0")
        self.assertEqual(usb_cdc.data.written, b"")


class Bluetooth(PadLinkCase):
    def test_advert_is_legal_and_names_the_service(self):
        self.link()
        advert = _bleio.adapter.advert
        self.assertLessEqual(len(advert), 31)
        fields, at = {}, 0
        while at < len(advert):
            fields[advert[at + 1]] = advert[at + 2:at + 1 + advert[at]]
            at += 1 + advert[at]
        self.assertEqual(at, len(advert))
        self.assertEqual(fields[0x07][::-1].hex(),
                         (padlink.NUS % 1).replace("-", "").lower())
        self.assertEqual(fields[0x08], b"SessKeys")

    def test_hmac_matches_the_standard_one(self):
        import hashlib as real
        padlink.hashlib = real
        for key in (b"short", b"k" * 64, b"long" * 40):
            self.assertEqual(padlink._Mac(key).digest(b"ab", b"cd"),
                             hmac.new(key, b"abcd", hashlib.sha256).digest())

    def test_key_check_then_lines_both_ways_in_small_packets(self):
        link = self.link()
        mac = Mac(packet=20)
        mac.handshake(link)
        self.assertTrue(link.ble)
        message = json.dumps({"v": {"t": "A title", "act": "x" * 300}, "p": None}).encode()
        mac.write(mac.channel.seal(message))
        self.assertEqual(list(link.read_lines()), [message])
        link.send("O 0123456789abcdef0123456789abcdef 2")      # longer than one packet
        link.send("PTT1")
        got = [mac.channel.unseal(line) for line in mac.lines]
        self.assertEqual(got, [b"O 0123456789abcdef0123456789abcdef 2", b"PTT1"])
        self.assertEqual(usb_cdc.data.written, b"")             # nothing leaked to USB

    def test_hidden_text_is_unreadable_on_the_air_and_readable_on_the_pad(self):
        link = self.link()
        mac = Mac()
        mac.handshake(link)
        words = "refactor the login page, then run the tests " * 4
        first, second = mac.channel.conceal(words.encode()), mac.channel.conceal(words.encode())
        self.assertNotEqual(first, second)                      # fresh every time
        self.assertNotIn(b"login", base64.b64decode(first))
        self.assertEqual(link.reveal(first), words)
        self.assertEqual(link.reveal(second), words)
        self.assertEqual(link.reveal("not base64 !!"), "")
        other = padlink.Link(KEY)                               # no trusted Mac
        self.assertEqual(other.reveal(first), "")
        self.assertIsNone(transport.SecureChannel(b"k").conceal(b"x"))

    def test_usb_is_ignored_while_bluetooth_is_trusted_and_returns_after(self):
        link = self.link()
        mac = Mac()
        mac.handshake(link)
        usb_cdc.data.incoming = b'{"v":null}\n'
        self.assertEqual(list(link.read_lines()), [])
        _bleio.adapter.sim_disconnect()
        self.assertEqual(list(link.read_lines()), [])
        self.assertFalse(link.ble)
        usb_cdc.data.incoming = b'{"v":null}\n'
        self.assertEqual(list(link.read_lines()), [b'{"v":null}'])
        link.send("H0")
        self.assertEqual(usb_cdc.data.written, b"H0\n")

    def test_stranger_gets_nothing_and_is_hung_up_on(self):
        link = self.link()
        stranger = Mac()
        stranger.connect()
        link.read_lines()
        stranger.write(b'{"v":{"t":"fake"},"p":{"id":"x","tool":"Bash","text":"ok"}}')
        usb_cdc.data.incoming = b'{"v":null}\n'
        self.assertEqual(list(link.read_lines()), [b'{"v":null}'])    # USB still works
        link.send("A deadbeef")
        self.assertEqual(stranger.lines, [])                    # nothing sent by radio
        self.assertEqual(usb_cdc.data.written, b"A deadbeef\n")
        self.clock += padlink.PROVE_WITHIN + 1
        link.read_lines()
        self.assertFalse(_bleio.adapter.connected)

    def test_wrong_key_fails_on_both_sides(self):
        link = self.link()
        other = Mac(key="z" * 64)
        other.connect()
        link.read_lines()
        other.write(other.channel.hello())
        link.read_lines()
        with self.assertRaises(ValueError):
            other.channel.answer(other.lines.pop(0))
        # A Mac that skips its own check and answers anyway is hung up on.
        other.write(b'{"ok":"' + b"0" * 32 + b'"}')
        link.read_lines()
        self.assertFalse(link.ble)
        self.assertFalse(_bleio.adapter.connected)

    def test_forged_altered_and_replayed_lines_are_dropped(self):
        link = self.link()
        mac = Mac(packet=180)
        mac.handshake(link)
        good = mac.channel.seal(b'{"fx":"done"}')
        mac.write(good)
        self.assertEqual(list(link.read_lines()), [b'{"fx":"done"}'])
        mac.write(good)                                         # replay
        mac.write(b'{"fx":"needs"}' + good[-24:])               # altered body
        mac.write(b'{"v":null}' + b"00000009" + b"0" * 16)      # made-up checksum
        mac.write(b'{"v":null}')                                # no checksum at all
        self.assertEqual(list(link.read_lines()), [])
        # ... and the same from the pad to the Mac.
        link.send("A 1234")
        line = mac.lines.pop(0)
        self.assertEqual(mac.channel.unseal(line), b"A 1234")
        self.assertIsNone(mac.channel.unseal(line))
        self.assertIsNone(mac.channel.unseal(b"D 1234" + line[-24:]))
        self.assertIsNone(mac.channel.unseal(b"A 1234"))

    def test_a_recorded_session_cannot_be_replayed_into_a_new_one(self):
        link = self.link()
        first = Mac(packet=180)
        first.handshake(link)
        recorded = first.channel.seal(b'{"fx":"done"}')
        link.send("A 1")
        recorded_from_pad = first.lines.pop(0)
        _bleio.adapter.sim_disconnect()
        link.read_lines()
        self.clock += 3
        link.read_lines()                                       # advertising again
        second = Mac(packet=180)
        second.handshake(link)
        second.write(recorded)
        self.assertEqual(list(link.read_lines()), [])
        self.assertIsNone(second.channel.unseal(recorded_from_pad))

    def test_advertises_again_after_every_disconnect(self):
        link = self.link()
        for round_number in range(1, 4):
            self.assertTrue(_bleio.adapter.advertising)
            self.assertEqual(_bleio.adapter.advert_starts, round_number)
            mac = Mac()
            mac.handshake(link)
            self.assertTrue(link.ble)
            _bleio.adapter.sim_disconnect()
            link.read_lines()
            self.clock += 3
            link.read_lines()

    def test_radio_errors_never_escape(self):
        link = self.link()
        mac = Mac()
        mac.handshake(link)
        _bleio.adapter.central["notify"] = lambda data: 1 / 0
        link.send("PTT0")                       # must not raise
        self.assertFalse(link.ble)
        self.assertFalse(_bleio.adapter.connected)

    def test_setup_failure_leaves_usb_working(self):
        original = _bleio.CharacteristicBuffer
        _bleio.CharacteristicBuffer = lambda *a, **k: (_ for _ in ()).throw(MemoryError())
        try:
            link = padlink.Link(KEY)
        finally:
            _bleio.CharacteristicBuffer = original
        self.assertIsNone(link._adapter)
        usb_cdc.data.incoming = b'{"v":null}\n'
        self.assertEqual(list(link.read_lines()), [b'{"v":null}'])


class Pieces(unittest.TestCase):
    def test_lines_survive_any_packet_boundaries(self):
        rng = random.Random(7)
        lines = [bytes(rng.choice(b"abc{}:\", 0123") for _ in range(rng.randrange(0, 400)))
                 for _ in range(200)]
        stream = b"".join(line + b"\n" for line in lines)
        for size in (1, 7, 20, 180, 4096):
            joiner = transport.LineAssembler()
            out = []
            for piece in transport.chunks(stream, size):
                self.assertLessEqual(len(piece), size)
                out.extend(joiner.feed(piece))
            self.assertEqual(out, lines)

    def test_endless_garbage_does_not_pile_up(self):
        joiner = transport.LineAssembler(limit=100)
        for _ in range(50):
            self.assertEqual(joiner.feed(b"x" * 64), [])
        self.assertLessEqual(len(joiner.pending), 100)
        self.assertEqual(joiner.feed(b"\nH0\n")[-1], b"H0")

    def test_firmware_and_helper_agree_on_packet_size(self):
        self.assertEqual(padlink.CHUNK, transport.CHUNK)


class UsbTransportOnAPty(unittest.TestCase):
    """The USB transport against a pseudo-terminal instead of the real port."""

    def test_open_send_receive_close(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        usb = transport.UsbTransport()
        usb.find_data_port = lambda: os.ttyname(slave)
        self.assertEqual(usb.open(), os.ttyname(slave))
        usb.send(b'{"v":null,"p":null}')
        self.assertEqual(os.read(master, 100), b'{"v":null,"p":null}\n')
        self.assertEqual(usb.receive(0.05), [])
        os.write(master, b"H1\nPT")
        self.assertEqual(usb.receive(0.5), [b"H1"])
        os.write(master, b"T1\n")
        self.assertEqual(usb.receive(0.5), [b"PTT1"])
        usb.close()
        self.assertIsNone(usb.fd)

    def test_no_port_means_not_found(self):
        usb = transport.UsbTransport()
        usb.find_data_port = lambda: None
        self.assertIsNone(usb.open())


class Stop(BaseException):
    pass


class ScriptedLink:
    """A transport that plays back a list of steps for the helper's main loop."""

    announce_search = True

    def __init__(self, kind, clock, steps):
        self.kind, self.clock, self.steps = kind, clock, list(steps)
        self.sent, self.opened, self.closed = [], 0, 0

    def _step(self):
        step = self.steps.pop(0) if self.steps else Stop()
        if isinstance(step, BaseException):
            raise step
        return step

    def open(self):
        self.opened += 1
        return self._step()

    def send(self, line):
        self.sent.append(line)

    def receive(self, timeout):
        seconds, lines = self._step()
        self.clock.now += seconds
        return lines

    def close(self):
        self.closed += 1


class HelperLoop(unittest.TestCase):
    """host/sessionkeys.py's main loop with everything around it replaced, so
    nothing here touches the real pad, the real Fn key or the spool folder."""

    def run_loop(self, kind, steps):
        import sessionkeys

        class Clock:
            now = 5000.0

            def time(self):
                return self.now

            def sleep(self, seconds):
                self.now += seconds

            def strftime(self, *args):
                return "00:00:00"

        class Fn:
            def __init__(self):
                self.calls = []

            def set(self, down):
                self.calls.append(down)

            def allowed(self):
                return True

        clock, fn, logs, pages = Clock(), Fn(), [], []
        link = ScriptedLink(kind, clock, steps)

        def build_view(sessions, now, page=0):
            pages.append(page)
            return None, None, []

        replaced = {
            "time": clock, "fn_key": fn, "touch_alive": lambda: None,
            "load_sessions": lambda: [], "build_view": build_view,
            "pending_request": lambda now: None, "play": lambda sound: None,
            "read_draft": lambda: None,
            "log": lambda *parts: logs.append(" ".join(str(p) for p in parts)),
        }
        saved = {name: getattr(sessionkeys, name) for name in replaced}
        saved_make = sessionkeys.transports.make_transport
        for name, value in replaced.items():
            setattr(sessionkeys, name, value)
        sessionkeys.transports.make_transport = lambda mode, log: link
        try:
            with self.assertRaises(Stop):
                sessionkeys.run(kind)
        finally:
            for name, value in saved.items():
                setattr(sessionkeys, name, value)
            sessionkeys.transports.make_transport = saved_make
        return link, fn.calls, logs, pages

    def test_usb_style_session(self):
        link, fn, logs, pages = self.run_loop("usb", [
            None,                               # pad not there yet
            "/dev/cu.test",                     # found
            (0.1, [b"H2"]),                     # heartbeat: page 2 is showing
            (0.1, [b"PTT1"]),
            (0.1, [b"PTT0", b"H2"]),
            OSError("unplugged"),
        ])
        self.assertEqual(link.sent[0], b'{"v":null,"p":null}')
        self.assertEqual(pages[:2], [0, 2])
        # released at start, released on connect, down, up, released on disconnect
        self.assertEqual(fn, [False, False, True, False, False])
        self.assertEqual(link.closed, 1)
        self.assertTrue(any("pad not found" in line for line in logs))
        self.assertTrue(any("connected on /dev/cu.test" in line for line in logs))
        self.assertTrue(any("pad disconnected: unplugged" in line for line in logs))

    def test_silence_for_eight_seconds_reconnects(self):
        link, fn, logs, _ = self.run_loop("usb", ["port"] + [(0.5, [])] * 18)
        self.assertEqual(link.closed, 1)
        self.assertTrue(any("no heartbeat" in line for line in logs))

    def test_bluetooth_releases_fn_when_pad_goes_quiet_mid_talk(self):
        link, fn, logs, _ = self.run_loop("ble", [
            "bluetooth",
            (0.1, [b"PTT1"]),
            (0.5, [b"H0"]), (0.5, [b"H0"]),     # held, pad still beating
            (0.5, []), (0.5, []), (0.5, []), (0.5, []), (0.5, []),
        ])
        self.assertEqual(fn[:4], [False, False, True, False])
        self.assertTrue(any("releasing Fn" in line for line in logs))
        self.assertEqual(link.closed, 0)        # the link itself was not torn down yet

    def test_usb_keeps_fn_through_a_quiet_spell_as_before(self):
        link, fn, logs, _ = self.run_loop("usb", [
            "port", (0.1, [b"PTT1"]), (0.5, []), (0.5, []), (0.5, []), (0.5, []), (0.5, []),
            (0.1, [b"PTT0"]),
        ])
        self.assertEqual(fn, [False, False, True, False])


class BridgeEndToEnd(unittest.TestCase):
    """Helper transport <-> real ble_bridge.py process <-> pad link code,
    with the stand-in 'bleak' in place of the radio."""

    def start(self, key=KEY, pad_key=KEY, packet="20"):
        self.notes = []
        command = [sys.executable, "-u", os.path.join(ROOT, "host", "ble_bridge.py")]
        os.environ.update(PYTHONPATH=FAKES, SIM_KEY=pad_key, SIM_PACKET=packet)
        link = transport.BleTransport(key.encode(), log=lambda *a: self.notes.append(a),
                                      command=command)
        self.addCleanup(link.stop)
        return link

    def open(self, link, tries=5):
        for _ in range(tries):
            where = link.open()
            if where:
                return where
        self.fail("never connected; notes: %r" % (self.notes,))

    def collect(self, link, wanted, seconds=3):
        got, end = [], time.time() + seconds
        while time.time() < end and wanted not in got:
            got.extend(link.receive(0.2))
        return got

    def test_connect_send_receive_in_small_and_large_packets(self):
        for packet in ("20", "185"):
            link = self.start(packet=packet)
            where = self.open(link)
            self.assertIn("bluetooth", where)
            self.assertIn("%d bytes" % min(int(packet), transport.CHUNK), where)
            self.assertIn(b"H0", self.collect(link, b"H0"))             # heartbeat
            link.send(json.dumps({"echo": "PTT1"}).encode())
            self.assertIn(b"PTT1", self.collect(link, b"PTT1"))
            long_text = "Q " + "9" * 400                                 # many packets
            link.send(json.dumps({"echo": long_text}).encode())
            self.assertIn(long_text.encode(), self.collect(link, long_text.encode()))
            link.send(b'{"sim":"long"}')
            self.assertIn(b"L" + b"x" * 150, self.collect(link, b"L" + b"x" * 150))
            link.stop()

    def test_drop_is_reported_and_reconnect_works(self):
        link = self.start()
        self.open(link)
        link.send(b'{"sim":"drop"}')
        with self.assertRaises(OSError):
            for _ in range(30):
                link.receive(0.2)
        link.close()
        self.open(link)                                                  # new key check too
        link.send(json.dumps({"echo": "J"}).encode())
        self.assertIn(b"J", self.collect(link, b"J"))

    def test_helper_asks_for_reconnect(self):
        link = self.start()
        self.open(link)
        link.close()                    # what the helper does after 8 silent seconds
        with self.assertRaises(OSError):
            link.send(b"x")
        self.open(link)
        self.assertIn(b"H0", self.collect(link, b"H0"))

    def test_wrong_key_is_an_error_not_a_connection(self):
        link = self.start(pad_key="z" * 64)
        with self.assertRaises(OSError) as caught:
            for _ in range(5):
                link.open()
        self.assertIn("key", str(caught.exception))

    def test_bridge_killed_by_macos_is_explained(self):
        link = self.start()
        self.open(link)
        os.kill(link.process.pid, signal.SIGABRT)
        with self.assertRaises(OSError) as caught:
            for _ in range(30):
                link.receive(0.2)
        self.assertIn("not allowed to use Bluetooth", str(caught.exception))
        self.assertIsNone(link.open())          # waits before trying again

    def test_missing_bleak_is_explained(self):
        link = self.start()
        os.environ["PYTHONPATH"] = os.path.join(FAKES, "nothing-here")
        link.command = [sys.executable, "-S", "-u", link.command[-1]]
        with self.assertRaises(OSError) as caught:
            for _ in range(5):
                link.open()
        self.assertIn("bleak", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=1)
