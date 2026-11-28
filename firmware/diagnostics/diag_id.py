# Ask the screen chip who it is and what state it is in.
# The HX8357D keeps its reply pin switched off until told to enable it
# (SETRGB with 0x80), so earlier read attempts could never have worked.

import time

import board
import digitalio
import displayio
from adafruit_hx8357 import HX8357
from fourwire import FourWire

displayio.release_displays()
try:
    board.SPI().deinit()
except Exception:
    pass


def out(pin, value):
    p = digitalio.DigitalInOut(pin)
    p.switch_to_output(value=value)
    return p


class Bang:
    def __enter__(self):
        self.sck, self.mosi = out(board.SCK, False), out(board.MOSI, False)
        self.cs, self.dc = out(board.D9, True), out(board.D10, True)
        self.miso = digitalio.DigitalInOut(board.MISO)
        self.miso.switch_to_input(pull=digitalio.Pull.DOWN)
        return self

    def __exit__(self, *args):
        for p in (self.sck, self.mosi, self.cs, self.dc, self.miso):
            p.deinit()

    def _byte(self, b):
        for bit in range(7, -1, -1):
            self.mosi.value = bool((b >> bit) & 1)
            self.sck.value = True
            self.sck.value = False

    def write(self, command, data=b"", wait=0):
        self.cs.value = False
        self.dc.value = False
        self._byte(command)
        self.dc.value = True
        for b in data:
            self._byte(b)
        self.cs.value = True
        time.sleep(wait)

    def read(self, command, count, pull):
        self.miso.switch_to_input(pull=pull)
        self.cs.value = False
        self.dc.value = False
        self._byte(command)
        self.dc.value = True
        result = []
        for _ in range(count):
            v = 0
            for _ in range(8):
                self.sck.value = True
                v = (v << 1) | int(self.miso.value)
                self.sck.value = False
            result.append(v)
        self.cs.value = True
        return " ".join("%02x" % v for v in result)

    def report(self, tag):
        for reg in (0xD0, 0x04, 0x09, 0x0A, 0x0B, 0x0C):
            print("ID", tag, "reg %02x" % reg,
                  "pulldown:", self.read(reg, 4, digitalio.Pull.DOWN),
                  "| pullup:", self.read(reg, 4, digitalio.Pull.UP))


with Bang() as b:
    b.write(0x01, wait=0.3)
    b.report("after-reset")
    b.write(0xB9, b"\xFF\x83\x57", wait=0.3)
    b.write(0xB3, b"\x80\x00\x06\x06")  # enable the reply pin
    b.write(0x3A, b"\x55")
    b.write(0x11, wait=0.2)
    b.write(0x29, wait=0.1)
    b.report("after-wake")
    b.write(0x01, wait=0.5)

bus = FourWire(board.SPI(), command=board.D10, chip_select=board.D9, baudrate=1_000_000)
display = HX8357(bus, width=480, height=320)
time.sleep(1.0)
displayio.release_displays()
board.SPI().deinit()
with Bang() as b:
    b.report("after-library")

print("ID done")
while True:
    time.sleep(1)
