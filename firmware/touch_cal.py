# Touchscreen calibration. Shows five + marks one at a time; press each one
# firmly with a fingernail. Raw readings print to the USB console so the
# Mac side can work out how touch positions map to screen positions.
# After the five marks, every press draws a dot where the raw reading maps
# with a rough built-in guess, and prints the raw values.

import time

import board
import displayio
import neopixel
import terminalio
import adafruit_tsc2007
from adafruit_display_text import label
from adafruit_hx8357 import HX8357
from fourwire import FourWire

displayio.release_displays()
bus = FourWire(board.SPI(), command=board.D10, chip_select=board.D9, baudrate=4_000_000)
display = HX8357(bus, width=480, height=320)
root = displayio.Group()
display.root_group = root

pixels = neopixel.NeoPixel(board.A0, 2, brightness=0.3, auto_write=True)
pixels.fill((0, 0, 40))

tsc = adafruit_tsc2007.TSC2007(board.I2C())

title = label.Label(terminalio.FONT, text="Press the + mark", scale=3, color=0xFFFFFF,
                    anchor_point=(0.5, 0.5), anchored_position=(240, 160))
root.append(title)
mark = label.Label(terminalio.FONT, text="+", scale=5, color=0xFFFF00,
                   anchor_point=(0.5, 0.5), anchored_position=(0, 0))
root.append(mark)

TARGETS = ((40, 40), (440, 40), (440, 280), (40, 280), (240, 160))


def read_press():
    """Wait for a firm press, average it, wait for release."""
    while True:
        if tsc.touched:
            samples = []
            start = time.monotonic()
            while tsc.touched and time.monotonic() - start < 0.6:
                point = tsc.touch
                if point["pressure"] > 100:
                    samples.append((point["x"], point["y"], point["pressure"]))
                time.sleep(0.01)
            while tsc.touched:
                time.sleep(0.01)
            if len(samples) >= 5:
                samples = samples[len(samples) // 4:]  # drop the first unsettled ones
                n = len(samples)
                return (sum(s[0] for s in samples) // n,
                        sum(s[1] for s in samples) // n,
                        sum(s[2] for s in samples) // n)
        time.sleep(0.01)


print("CAL start")
for index, (px, py) in enumerate(TARGETS):
    mark.anchored_position = (px, py)
    title.text = "Press the + mark (%d of %d)" % (index + 1, len(TARGETS))
    title.anchored_position = (240, 160 if index < 4 else 60)
    x, y, z = read_press()
    print("CAL point", index, "screen", px, py, "raw", x, y, z)
    pixels.fill((0, 80, 0))
    time.sleep(0.3)
    pixels.fill((0, 0, 40))

mark.text = ""
title.text = "Done. Press anywhere."
title.anchored_position = (240, 160)
print("CAL done")
while True:
    x, y, z = read_press()
    print("CAL free raw", x, y, z)
