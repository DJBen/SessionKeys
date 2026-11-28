# SessionKeys - first hardware test (CircuitPython, Feather nRF52840 Express)
#
# What it should do:
#   - Screen shows "SessionKeys test" and one line per key.
#   - Both key lights glow dim blue.
#   - Pressing a key turns its light green and the screen line says PRESSED.
#
# Libraries needed in /lib on the CIRCUITPY drive:
#   adafruit_hx8357, adafruit_display_text, neopixel

import time

import board
import digitalio
import displayio
import neopixel
import terminalio
from adafruit_display_text import label
from adafruit_hx8357 import HX8357
from fourwire import FourWire

# ---- Wiring: change these two lines if your wires are on other pins ----
KEY_PINS = (board.D11, board.D12)  # or (board.A1, board.A2)
PIXEL_PIN = board.A0
# -------------------------------------------------------------------------

IDLE = (0, 0, 40)
PRESSED = (0, 80, 0)

# Screen: 3.5" TFT FeatherWing, CS on D9, DC on D10.
displayio.release_displays()
# A slower bus than the 24 MHz default; the default left this screen blank.
bus = FourWire(board.SPI(), command=board.D10, chip_select=board.D9, baudrate=4_000_000)
display = HX8357(bus, width=480, height=320)

root = displayio.Group()
display.root_group = root
root.append(label.Label(terminalio.FONT, text="SessionKeys test", scale=3, x=20, y=30))

lines = []
for i in range(len(KEY_PINS)):
    line = label.Label(terminalio.FONT, text="", scale=3, x=20, y=110 + i * 70)
    root.append(line)
    lines.append(line)

# Key lights, chained: Key 1 is pixel 0, Key 2 is pixel 1.
pixels = neopixel.NeoPixel(PIXEL_PIN, len(KEY_PINS), brightness=0.3, auto_write=True)

# Key switches: pressed connects the pin to ground, so pressed reads False.
keys = []
for pin in KEY_PINS:
    key = digitalio.DigitalInOut(pin)
    key.switch_to_input(pull=digitalio.Pull.UP)
    keys.append(key)

last = [None] * len(keys)
while True:
    for i, key in enumerate(keys):
        down = not key.value
        if down != last[i]:
            last[i] = down
            pixels[i] = PRESSED if down else IDLE
            lines[i].text = "Key {}: {}".format(i + 1, "PRESSED" if down else "up")
            print("key", i + 1, "down" if down else "up")
    time.sleep(0.01)
