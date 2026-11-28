# Second three-phase screen test. Key lights show the phase.
#
#   RED lights    raw hardware SPI sends the HX8357 library's full setup list
#                 -> speckle or black means the list is fine; white means the
#                    list itself upsets this screen
#   GREEN lights  displayio with a minimal setup list, then draws
#                 -> solid green, then the word HELLO
#   BLUE lights   raw hardware SPI: minimal wake, then paints the screen
#                 -> solid colour (ideally blue)
# Between phases the lights go off and the screen resets to plain white.

import time

import adafruit_hx8357
import board
import busio
import digitalio
import displayio
import neopixel
import terminalio
from adafruit_display_text import label
from busdisplay import BusDisplay
from fourwire import FourWire

displayio.release_displays()
try:
    board.SPI().deinit()
except Exception:
    pass

pixels = neopixel.NeoPixel(board.A0, 2, brightness=0.3, auto_write=True)

MINIMAL = (
    b"\x01\x80\x96"      # software reset, wait 150 ms
    b"\x3a\x01\x55"      # 16-bit colour
    b"\x36\x01\x28"      # landscape, BGR
    b"\x11\x80\x96"      # sleep out, wait 150 ms
    b"\x29\x80\x32"      # display on, wait 50 ms
)


def out(pin, value):
    p = digitalio.DigitalInOut(pin)
    p.switch_to_output(value=value)
    return p


class Raw:
    """Hardware SPI with hand-driven chip-select and command pins."""

    def __init__(self, baudrate):
        self.spi = busio.SPI(board.SCK, MOSI=board.MOSI)
        self.cs, self.dc = out(board.D9, True), out(board.D10, True)
        while not self.spi.try_lock():
            pass
        self.spi.configure(baudrate=baudrate)

    def close(self):
        self.spi.unlock()
        self.spi.deinit()
        self.cs.deinit()
        self.dc.deinit()

    def command(self, command, data=b""):
        self.cs.value = False
        self.dc.value = False
        self.spi.write(bytes([command]))
        self.dc.value = True
        if data:
            self.spi.write(data)
        self.cs.value = True

    def sequence(self, seq):
        i = 0
        while i < len(seq):
            command = seq[i]
            count = seq[i + 1]
            delay = bool(count & 0x80)
            count &= 0x7F
            self.command(command, bytes(seq[i + 2:i + 2 + count]))
            i += 2 + count
            if delay:
                ms = seq[i]
                time.sleep(0.5 if ms == 255 else ms / 1000)
                i += 1


def reset_screen():
    pixels.fill((0, 0, 0))
    raw = Raw(1_000_000)
    raw.command(0x01)
    raw.close()
    time.sleep(2.0)


while True:
    reset_screen()
    print("PHASE2 red: raw SPI, library's full list")
    pixels.fill((80, 0, 0))
    raw = Raw(1_000_000)
    raw.sequence(adafruit_hx8357._INIT_SEQUENCE)
    raw.close()
    time.sleep(4)

    reset_screen()
    print("PHASE2 green: displayio, minimal list")
    pixels.fill((0, 80, 0))
    bus = FourWire(board.SPI(), command=board.D10, chip_select=board.D9, baudrate=1_000_000)
    display = BusDisplay(bus, MINIMAL, width=480, height=320)
    bitmap = displayio.Bitmap(480, 320, 1)
    palette = displayio.Palette(1)
    palette[0] = 0x00FF00
    group = displayio.Group()
    group.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    display.root_group = group
    time.sleep(3)
    palette[0] = 0x000000
    group.append(label.Label(terminalio.FONT, text="HELLO", scale=8, x=60, y=160))
    time.sleep(3)
    displayio.release_displays()
    board.SPI().deinit()

    reset_screen()
    print("PHASE2 blue: raw SPI wake and paint")
    pixels.fill((0, 0, 80))
    raw = Raw(8_000_000)
    raw.sequence(MINIMAL)
    raw.command(0x2A, b"\x00\x00\x01\xDF")  # columns 0..479
    raw.command(0x2B, b"\x00\x00\x01\x3F")  # rows 0..319
    row = b"\x00\x1F" * 480               # one row of pure blue in RGB565
    raw.cs.value = False
    raw.dc.value = False
    raw.spi.write(b"\x2C")
    raw.dc.value = True
    for _ in range(320):
        raw.spi.write(row)
    raw.cs.value = True
    raw.close()
    time.sleep(4)
