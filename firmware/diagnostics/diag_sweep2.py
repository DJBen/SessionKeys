# Sweep 2. Starts from the one recipe known to wake this screen (the HX8357
# library's setup list sent by raw SPI at 1 MHz) and changes one thing a step.
# In each step the key lights show a colour and the program tries to paint
# the whole screen. A step works if the screen turns a solid colour.
#
#   RED     raw, 1 MHz, library list                      (baseline)
#   YELLOW  raw, 8 MHz, library list                      (is speed a problem?)
#   GREEN   raw, 1 MHz, library list, chip-select lifted
#           between each command and its data             (what displayio does)
#   CYAN    raw, 1 MHz, short list with long waits        (is the full list needed?)
#   BLUE    displayio + HX8357 library, 1 MHz, with chip-select held low
#   PURPLE  same as blue at 8 MHz
# Between steps the lights go off and the screen resets to plain white.

import time

import adafruit_hx8357
import board
import busio
import digitalio
import displayio
import neopixel
from fourwire import FourWire

displayio.release_displays()
try:
    board.SPI().deinit()
except Exception:
    pass

pixels = neopixel.NeoPixel(board.A0, 2, brightness=0.3, auto_write=True)

FULL = adafruit_hx8357._INIT_SEQUENCE
SHORT = (
    b"\x01\x80\xff"      # software reset, wait 500 ms
    b"\x3a\x01\x55"      # 16-bit colour
    b"\x11\x80\xff"      # sleep out, wait 500 ms
    b"\x29\x80\x96"      # display on, wait 150 ms
)


def out(pin, value):
    p = digitalio.DigitalInOut(pin)
    p.switch_to_output(value=value)
    return p


def raw(baudrate, seq, rgb565=None, split_cs=False):
    spi = busio.SPI(board.SCK, MOSI=board.MOSI)
    cs, dc = out(board.D9, True), out(board.D10, True)
    while not spi.try_lock():
        pass
    spi.configure(baudrate=baudrate)

    def command(c, data=b"", split=False):
        cs.value = False
        dc.value = False
        spi.write(bytes([c]))
        if split:
            cs.value = True
            cs.value = False
        dc.value = True
        if data:
            spi.write(data)
        cs.value = True

    i = 0
    while i < len(seq):
        c = seq[i]
        count = seq[i + 1]
        delay = bool(count & 0x80)
        count &= 0x7F
        command(c, bytes(seq[i + 2:i + 2 + count]), split_cs)
        i += 2 + count
        if delay:
            ms = seq[i]
            time.sleep(0.5 if ms == 255 else ms / 1000)
            i += 1

    if rgb565 is not None:
        command(0x2A, b"\x00\x00\x01\xDF")
        command(0x2B, b"\x00\x00\x01\xDF")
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


def library(baudrate, colour):
    cs = out(board.D9, False)  # hold the screen selected the whole time
    spi = busio.SPI(board.SCK, MOSI=board.MOSI)
    bus = FourWire(spi, command=board.D10, chip_select=None, baudrate=baudrate)
    display = adafruit_hx8357.HX8357(bus, width=480, height=320)
    bitmap = displayio.Bitmap(480, 320, 1)
    palette = displayio.Palette(1)
    palette[0] = colour
    group = displayio.Group()
    group.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    display.root_group = group
    time.sleep(6)
    displayio.release_displays()
    spi.deinit()
    cs.deinit()


def gap():
    pixels.fill((0, 0, 0))
    raw(1_000_000, b"\x01\x80\x96")
    time.sleep(2)


while True:
    gap()
    print("SWEEP2 red: raw 1 MHz, library list")
    pixels.fill((80, 0, 0))
    raw(1_000_000, FULL, 0xF800)
    time.sleep(4)

    gap()
    print("SWEEP2 yellow: raw 8 MHz, library list")
    pixels.fill((70, 50, 0))
    raw(8_000_000, FULL, 0xFFE0)
    time.sleep(4)

    gap()
    print("SWEEP2 green: raw 1 MHz, chip-select lifted mid-command")
    pixels.fill((0, 80, 0))
    raw(1_000_000, FULL, 0x07E0, split_cs=True)
    time.sleep(4)

    gap()
    print("SWEEP2 cyan: raw 1 MHz, short list, long waits")
    pixels.fill((0, 60, 60))
    raw(1_000_000, SHORT, 0x07FF)
    time.sleep(4)

    gap()
    print("SWEEP2 blue: displayio 1 MHz, chip-select held low")
    pixels.fill((0, 0, 80))
    library(1_000_000, 0x0000FF)

    gap()
    print("SWEEP2 purple: displayio 8 MHz, chip-select held low")
    pixels.fill((60, 0, 60))
    library(8_000_000, 0xFF00FF)
