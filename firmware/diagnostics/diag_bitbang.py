# Screen wake-up test with hand-toggled pins (no SPI hardware, very slow clock).
# If the four picture wires reach the screen, it leaves pure white and then
# flips between normal and inverted colours once a second.
# Key lights blink purple in step with each flip so you know it is running.

import time

import board
import digitalio
import displayio
import neopixel

displayio.release_displays()
try:
    board.SPI().deinit()
except Exception:
    pass

pixels = neopixel.NeoPixel(board.A0, 2, brightness=0.3, auto_write=True)


def out(pin, value):
    p = digitalio.DigitalInOut(pin)
    p.switch_to_output(value=value)
    return p


sck = out(board.SCK, False)
mosi = out(board.MOSI, False)
cs = out(board.D9, True)
dc = out(board.D10, True)


def send(command, data=b""):
    cs.value = False
    dc.value = False
    _byte(command)
    dc.value = True
    for b in data:
        _byte(b)
    cs.value = True


def _byte(b):
    for bit in range(7, -1, -1):
        mosi.value = bool((b >> bit) & 1)
        sck.value = True
        sck.value = False


send(0x01)  # software reset
time.sleep(0.3)
send(0xB9, b"\xFF\x83\x57")  # enable extended commands (HX8357D)
time.sleep(0.3)
send(0x3A, b"\x55")  # 16-bit colour
send(0x11)  # sleep out
time.sleep(0.2)
send(0x29)  # display on
time.sleep(0.1)
print("BB init sent")

inverted = False
while True:
    inverted = not inverted
    send(0x21 if inverted else 0x20)  # invert on / off
    pixels.fill((40, 0, 40) if inverted else (0, 0, 0))
    print("BB invert", inverted)
    time.sleep(1.0)
