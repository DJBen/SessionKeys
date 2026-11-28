#!/usr/bin/env python3
"""Bluetooth bridge for the SessionKeys helper.

Started by host/transport.py, not by hand. It finds the pad, connects, and
then simply carries lines both ways:

    standard input    D<line>  send this line to the pad
                      R        hang up and look for the pad again
    standard output   D<line>  a line the pad sent
                      U<text>  connected          X<text>  disconnected
                      L<text>  a note for the log .        still alive

It knows nothing about what the lines mean and holds no key: the helper
checks every line itself. Needs the 'bleak' library (pip install bleak).

To try it by hand:  python3 host/ble_bridge.py   then watch for a U line.
"""

import asyncio
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from transport import CHUNK, LineAssembler, chunks  # noqa: E402

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"     # Nordic UART Service
TO_PAD = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
FROM_PAD = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
NAMES = ("SessKeys", "SessionKeys")     # advertised (short) and full name
SCAN_SECONDS = 5.0
CONNECT_SECONDS = 15.0
WRITE_SECONDS = 5.0


def emit(kind, text=b""):
    if isinstance(text, str):
        text = text.encode("utf-8", "replace")
    sys.stdout.buffer.write(kind + text.replace(b"\n", b" ") + b"\n")
    sys.stdout.buffer.flush()


def is_pad(device, advert):
    """True for an advertisement that looks like the pad's."""
    if SERVICE not in [uuid.lower() for uuid in advert.service_uuids]:
        return False
    return (advert.local_name or device.name) in NAMES


async def serve(client, commands, dropped):
    """Carry lines until the link drops or the helper asks to hang up."""
    to_pad = client.services.get_characteristic(TO_PAD)
    if to_pad is None:
        return "the pad does not offer the expected service"
    joiner = LineAssembler()

    def from_pad(_characteristic, data):
        for line in joiner.feed(data):
            emit(b"D", line)

    await client.start_notify(FROM_PAD, from_pad)

    def packet_size():
        # The most bytes one packet can carry, as agreed with the pad (the
        # "MTU"). It can still grow shortly after connecting, so ask each time.
        return max(20, min(CHUNK, to_pad.max_write_without_response_size))

    emit(b"U", "%s, %d bytes per packet" % (client.name or "pad", packet_size()))
    waiting_drop = asyncio.ensure_future(dropped.wait())
    try:
        while True:
            waiting_command = asyncio.ensure_future(commands.get())
            await asyncio.wait({waiting_command, waiting_drop},
                               return_when=asyncio.FIRST_COMPLETED)
            if not waiting_command.done():
                waiting_command.cancel()
                return "the pad went away"
            command = waiting_command.result()
            if command is None:
                raise EOFError
            if command[:1] == b"R":
                return "the helper asked to reconnect"
            if command[:1] == b"D":
                # Each piece is acknowledged by the pad before the next is sent,
                # so nothing is lost and a dead link is noticed at once.
                for piece in chunks(command[1:] + b"\n", packet_size()):
                    await asyncio.wait_for(
                        client.write_gatt_char(to_pad, piece, response=True), WRITE_SECONDS)
            if dropped.is_set():
                return "the pad went away"
    finally:
        waiting_drop.cancel()


async def main():
    try:
        from bleak import BleakClient, BleakScanner
        from bleak.exc import BleakError
    except ImportError:
        emit(b"L", "the 'bleak' library is not installed for " + sys.executable)
        return 3

    loop = asyncio.get_running_loop()
    commands = asyncio.Queue()

    def read_commands():
        for line in sys.stdin.buffer:
            loop.call_soon_threadsafe(commands.put_nowait, line.rstrip(b"\n"))
        loop.call_soon_threadsafe(commands.put_nowait, None)     # the helper has gone

    threading.Thread(target=read_commands, daemon=True).start()

    async def keep_alive():
        while True:
            await asyncio.sleep(5)
            emit(b".")

    alive = asyncio.ensure_future(keep_alive())
    searching = False
    trouble = None
    try:
        while True:
            # Anything queued while not connected is stale; the helper resends.
            while not commands.empty():
                if commands.get_nowait() is None:
                    return 0
            if not searching:
                emit(b"L", "looking for the pad")
                searching = True
            try:
                device = await BleakScanner.find_device_by_filter(
                    is_pad, timeout=SCAN_SECONDS, service_uuids=[SERVICE])
            except BleakError as error:
                if str(error) != trouble:       # say it once, not every 10 s
                    trouble = str(error)
                    emit(b"L", "cannot scan: %s" % trouble)
                await asyncio.sleep(10)
                continue
            trouble = None
            if device is None:
                continue
            searching = False
            dropped = asyncio.Event()
            client = BleakClient(device, disconnected_callback=lambda _client: dropped.set(),
                                 services=[SERVICE], timeout=CONNECT_SECONDS)
            reason = "could not connect"
            try:
                await client.connect()
                reason = await serve(client, commands, dropped)
            except EOFError:
                return 0
            except (BleakError, asyncio.TimeoutError, OSError) as error:
                reason = "%s: %s" % (type(error).__name__, error)
            finally:
                try:
                    await asyncio.wait_for(client.disconnect(), 5)
                except Exception:       # already gone, or the radio is off
                    pass
            emit(b"X", reason)
            await asyncio.sleep(1)
    finally:
        alive.cancel()


if __name__ == "__main__":
    try:
        code = asyncio.run(main())
    except (KeyboardInterrupt, BrokenPipeError):
        code = 0
    # The command-reader thread is still blocked on stdin; a normal exit would
    # trip over it ("could not acquire lock ... at interpreter shutdown").
    try:
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(code or 0)
