# Speed and method sweep. In each step the key lights show a colour and the
# program tries to paint the whole screen that same colour. A step works if
# the screen turns a solid colour while those lights are on.
#
#   RED     raw SPI, 1 MHz          YELLOW  raw SPI, 2 MHz
#   GREEN   raw SPI, 4 MHz          CYAN    displayio, 250 kHz
#   BLUE    displayio, 1 MHz        PURPLE  displayio, 1 MHz, SPI without MISO
# Between steps the lights go off and the screen resets to plain white.

import time

import board
import busio
import digitalio
import displayio
import neopixel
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


def raw_paint(baudrate, rgb565, reset_only=False):
    spi = busio.SPI(board.SCK, MOSI=board.MOSI)
    cs, dc = out(board.D9, True), out(board.D10, True)
    while not spi.try_lock():
        pass
    spi.configure(baudrate=baudrate)

    def command(c, data=b"", wait=0):
        cs.value = False
        dc.value = False
        spi.write(bytes([c]))
        dc.value = True
        if data:
            spi.write(data)
        cs.value = True
        time.sleep(wait)

    command(0x01, wait=0.15)
    if not reset_only:
        command(0x3A, b"\x55")
        command(0x36, b"\x28")
        command(0x11, wait=0.15)
        command(0x29, wait=0.05)
        command(0x2A, b"\x00\x00\x01\xDF")
        command(0x2B, b"\x00\x00\x01\x3F")
        row = bytes([rgb565 >> 8, rgb565 & 0xFF]) * 480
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


def displayio_paint(baudrate, colour, with_miso):
    if with_miso:
        spi = board.SPI()
    else:
        spi = busio.SPI(board.SCK, MOSI=board.MOSI)
    bus = FourWire(spi, command=board.D10, chip_select=board.D9, baudrate=baudrate)
    display = BusDisplay(bus, MINIMAL, width=480, height=320)
    bitmap = displayio.Bitmap(480, 320, 1)
    palette = displayio.Palette(1)
    palette[0] = colour
    group = displayio.Group()
    group.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    display.root_group = group
    time.sleep(12 if baudrate < 1_000_000 else 5)
    displayio.release_displays()
    spi.deinit()


def gap():
    pixels.fill((0, 0, 0))
    raw_paint(1_000_000, 0, reset_only=True)
    time.sleep(2)


while True:
    gap()
    print("SWEEP red: raw 1 MHz")
    pixels.fill((80, 0, 0))
    raw_paint(1_000_000, 0xF800)
    time.sleep(4)

    gap()
    print("SWEEP yellow: raw 2 MHz")
    pixels.fill((70, 50, 0))
    raw_paint(2_000_000, 0xFFE0)
    time.sleep(4)

    gap()
    print("SWEEP green: raw 4 MHz")
    pixels.fill((0, 80, 0))
    raw_paint(4_000_000, 0x07E0)
    time.sleep(4)

    gap()
    print("SWEEP cyan: displayio 250 kHz")
    pixels.fill((0, 60, 60))
    displayio_paint(250_000, 0x00FFFF, True)

    gap()
    print("SWEEP blue: displayio 1 MHz")
    pixels.fill((0, 0, 80))
    displayio_paint(1_000_000, 0x0000FF, True)

    gap()
    print("SWEEP purple: displayio 1 MHz, no MISO")
    pixels.fill((60, 0, 60))
    displayio_paint(1_000_000, 0xFF00FF, False)
