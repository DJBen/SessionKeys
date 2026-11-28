# Test the theory that the Feather's pin 10 (the screen's command/data line)
# is not reaching the screen board.
#
# Needs one extra jumper wire between the spare socket beside pin 10 and the
# spare socket beside pin A1. The program then uses A1 to drive that line.
#
#   Key lights dim white : waiting. Fit the jumper, then press Key 1.
#   Key lights red       : painting the screen red with the direct method.
#   Key lights green     : the normal library is drawing text.

import time

import adafruit_hx8357
import board
import busio
import digitalio
import displayio
import neopixel
import terminalio
from adafruit_display_text import label
from fourwire import FourWire

displayio.release_displays()
try:
    board.SPI().deinit()
except Exception:
    pass

pixels = neopixel.NeoPixel(board.A0, 2, brightness=0.3, auto_write=True)
pixels.fill((15, 15, 15))

key1 = digitalio.DigitalInOut(board.D11)
key1.switch_to_input(pull=digitalio.Pull.UP)
print("DC waiting for Key 1")
while key1.value:
    time.sleep(0.02)

# 1. Does a signal on A1 come back on pin 10 through the jumper?
a1 = digitalio.DigitalInOut(board.A1)
a1.switch_to_output(value=False)
d10 = digitalio.DigitalInOut(board.D10)
d10.switch_to_input(pull=digitalio.Pull.UP)
time.sleep(0.01)
low_follows = not d10.value
a1.value = True
d10.switch_to_input(pull=digitalio.Pull.DOWN)
time.sleep(0.01)
high_follows = d10.value
LINK = "pin 10 follows A1: low=%s high=%s" % (low_follows, high_follows)
print("DC", LINK)
a1.deinit()
d10.switch_to_input(pull=None)  # leave pin 10 floating; A1 drives the line now

# 2. Direct method: full setup list, then paint red, with A1 as command/data.
pixels.fill((80, 0, 0))
spi = busio.SPI(board.SCK, MOSI=board.MOSI)
cs = digitalio.DigitalInOut(board.D9)
cs.switch_to_output(value=True)
dc = digitalio.DigitalInOut(board.A1)
dc.switch_to_output(value=True)
while not spi.try_lock():
    pass
spi.configure(baudrate=1_000_000)


def command(c, data=b""):
    cs.value = False
    dc.value = False
    spi.write(bytes([c]))
    dc.value = True
    if data:
        spi.write(data)
    cs.value = True


seq = adafruit_hx8357._INIT_SEQUENCE
i = 0
while i < len(seq):
    c = seq[i]
    count = seq[i + 1]
    delay = bool(count & 0x80)
    count &= 0x7F
    command(c, bytes(seq[i + 2:i + 2 + count]))
    i += 2 + count
    if delay:
        ms = seq[i]
        time.sleep(0.5 if ms == 255 else ms / 1000)
        i += 1
command(0x2A, b"\x00\x00\x01\xDF")
command(0x2B, b"\x00\x00\x01\xDF")
row = b"\xF8\x00" * 480
cs.value = False
dc.value = False
spi.write(b"\x2C")
dc.value = True
for _ in range(320):
    spi.write(row)
cs.value = True
spi.unlock()
spi.deinit()
cs.deinit()
dc.deinit()
print("DC raw paint done")
time.sleep(4)

# 3. Normal library, with A1 as command/data.
pixels.fill((0, 80, 0))
bus = FourWire(board.SPI(), command=board.A1, chip_select=board.D9, baudrate=4_000_000)
display = adafruit_hx8357.HX8357(bus, width=480, height=320)
root = displayio.Group()
display.root_group = root
root.append(label.Label(terminalio.FONT, text="IT WORKS", scale=6, x=40, y=120))
root.append(label.Label(terminalio.FONT, text="SessionKeys", scale=3, x=40, y=220))
print("DC library draw done")

while True:
    print("DC result:", LINK)
    time.sleep(2)
