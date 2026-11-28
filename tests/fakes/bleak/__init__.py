"""A stand-in for the 'bleak' library, used only by tests/test_link.py.

Instead of a radio it runs the pad's real link code (firmware/padlink.py, on
top of the fake _bleio next to this folder) inside the bridge process, so the
helper, the bridge and the pad's link code can be exercised together.

The simulated pad sends a heartbeat every 0.2 s and obeys a few test orders
sent as ordinary (checked) lines: {"echo": text} is sent back as a pad line,
{"sim": "drop"} makes the pad vanish, {"sim": "long"} sends a long line.

Environment: SIM_KEY is the pad's key, SIM_PACKET the bytes per packet.
"""

import asyncio
import json
import os
import sys
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))                                   # tests/fakes
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))),
                                "firmware"))

import _bleio  # noqa: E402
import padlink  # noqa: E402

Advert = namedtuple("Advert", "local_name service_uuids")
Device = namedtuple("Device", "name address")
PACKET = int(os.environ.get("SIM_PACKET", "20"))
_pad = {"link": None, "task": None}


async def _run_pad():
    link = _pad["link"]
    beat = 0.0
    loop = asyncio.get_running_loop()
    while True:
        for line in link.read_lines():
            order = json.loads(line)
            if "echo" in order:
                link.send(order["echo"])
            elif order.get("sim") == "long":
                link.send("L" + "x" * 150)
            elif order.get("sim") == "drop":
                _bleio.adapter.sim_disconnect()
        if link.ble and loop.time() - beat > 0.2:
            beat = loop.time()
            link.send("H0")
        await asyncio.sleep(0.01)


def _ensure_pad():
    if _pad["link"] is None:
        _pad["link"] = padlink.Link(os.environ.get("SIM_KEY", ""))
        _pad["task"] = asyncio.ensure_future(_run_pad())


class BleakScanner:
    @classmethod
    async def find_device_by_filter(cls, filterfunc, timeout=10.0, service_uuids=None):
        _ensure_pad()
        await asyncio.sleep(0.05)
        advert = _bleio.adapter.advert
        if not _bleio.adapter.advertising or not advert:
            await asyncio.sleep(0.2)
            return None
        # Decode the advertising packet the pad code really built.
        fields, at = {}, 0
        while at < len(advert):
            fields[advert[at + 1]] = advert[at + 2:at + 1 + advert[at]]
            at += 1 + advert[at]
        raw = fields[0x07][::-1].hex()
        uuid = "-".join((raw[:8], raw[8:12], raw[12:16], raw[16:20], raw[20:]))
        device = Device(None, "sim")
        found = Advert(fields[0x08].decode(), [uuid])
        if service_uuids and uuid not in service_uuids:
            return None
        return device if filterfunc(device, found) else None


class _Characteristic:
    def __init__(self, uuid):
        self.uuid = uuid
        self.max_write_without_response_size = PACKET


class _Services:
    def get_characteristic(self, uuid):
        return _Characteristic(uuid) if uuid in _bleio.adapter.characteristics else None


class BleakClient:
    def __init__(self, device, disconnected_callback=None, services=None, *, timeout=30):
        self.name = "SessionKeys"
        self.services = _Services()
        self._gone = disconnected_callback
        self._watch = None

    async def connect(self):
        loop = asyncio.get_running_loop()
        self._notify = None
        _bleio.adapter.sim_connect(
            lambda data: loop.call_soon(self._notify, None, bytearray(data)), PACKET)
        self._watch = asyncio.ensure_future(self._watch_link())

    async def _watch_link(self):
        while _bleio.adapter.connected:
            await asyncio.sleep(0.02)
        if self._gone:
            self._gone(self)

    async def start_notify(self, uuid, callback):
        self._notify = callback
        _bleio.adapter.sim_subscribe()

    async def write_gatt_char(self, characteristic, data, response=None):
        from .exc import BleakError
        if len(data) > PACKET:
            raise BleakError("write longer than the packet size")
        try:
            _bleio.adapter.sim_write(characteristic.uuid, data)
        except _bleio.BluetoothError as error:
            raise BleakError(str(error))
        await asyncio.sleep(0.002)

    async def disconnect(self):
        _bleio.adapter.sim_disconnect()
