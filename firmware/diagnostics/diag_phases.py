# Three-phase screen test. The key lights show which phase is running.
#
#   RED lights    hand-toggled pins wake the screen        -> expect speckle
#   GREEN lights  hardware SPI at 1 MHz wakes the screen   -> expect speckle
#   BLUE lights   the normal library at 1 MHz draws        -> expect solid red,
#                                                             green, then blue
# Between phases the lights go off and the screen is reset (back to white).

import time

import board
import busio
import digitalio
import displayio
import neopixel
from adafruit_hx8357 import HX8357
from fourwire import FourWire

displayio.release_displays()
try:
    board.SPI().deinit()
except Exception:
    pass

pixels = neopixel.NeoPixel(board.A0, 2, brightness=0.3, auto_write=True)

WAKE = (
    (0xB9, b"\xFF\x83\x57", 0.3),  # enable extended commands
    (0x3A, b"\x55", 0),            # 16-bit colour
    (0x11, b"", 0.2),              # sleep out
    (0x29, b"", 0.1),              # display on
)


def out(pin, value):
    p = digitalio.DigitalInOut(pin)
    p.switch_to_output(value=value)
    return p


def bitbang(commands):
    sck, mosi = out(board.SCK, False), out(board.MOSI, False)
    cs, dc = out(board.D9, True), out(board.D10, True)

    def byte(b):
        for bit in range(7, -1, -1):
            mosi.value = bool((b >> bit) & 1)
            sck.value = True
            sck.value = False

    for command, data, wait in commands:
        cs.value = False
        dc.value = False
        byte(command)
        dc.value = True
        for b in data:
            byte(b)
        cs.value = True
        time.sleep(wait)
    for p in (sck, mosi, cs, dc):
        p.deinit()


def hardware(commands):
    spi = busio.SPI(board.SCK, MOSI=board.MOSI)
    cs, dc = out(board.D9, True), out(board.D10, True)
    while not spi.try_lock():
        pass
    spi.configure(baudrate=1_000_000)
    for command, data, wait in commands:
        cs.value = False
        dc.value = False
        spi.write(bytes([command]))
        dc.value = True
        if data:
            spi.write(data)
        cs.value = True
        time.sleep(wait)
    spi.unlock()
    spi.deinit()
    cs.deinit()
    dc.deinit()


def reset_screen():
    pixels.fill((0, 0, 0))
    bitbang(((0x01, b"", 0.3),))  # software reset: back to plain white
    time.sleep(1.5)


while True:
    reset_screen()
    print("PHASE red: bit-bang wake")
    pixels.fill((80, 0, 0))
    bitbang(WAKE)
    time.sleep(4)

    reset_screen()
    print("PHASE green: hardware SPI wake")
    pixels.fill((0, 80, 0))
    hardware(WAKE)
    time.sleep(4)

    reset_screen()
    print("PHASE blue: library draw")
    pixels.fill((0, 0, 80))
    bus = FourWire(board.SPI(), command=board.D10, chip_select=board.D9, baudrate=1_000_000)
    display = HX8357(bus, width=480, height=320)
    bitmap = displayio.Bitmap(480, 320, 1)
    palette = displayio.Palette(1)
    group = displayio.Group()
    group.append(displayio.TileGrid(bitmap, pixel_shader=palette))
    display.root_group = group
    for colour in (0xFF0000, 0x00FF00, 0x0000FF):
        palette[0] = colour
        time.sleep(2.5)
    displayio.release_displays()
    board.SPI().deinit()
