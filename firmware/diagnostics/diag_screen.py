# Screen diagnostic: checks whether the Feather can talk to the screen board.
# Copy to CIRCUITPY as code.py to run. Results print to the USB serial port.

import time

import board
import digitalio
import displayio
from adafruit_hx8357 import HX8357
from fourwire import FourWire

displayio.release_displays()

# 1. I2C scan: the touch controller on the screen board answers at 0x48.
i2c = board.I2C()
while not i2c.try_lock():
    pass
print("DIAG i2c:", [hex(a) for a in i2c.scan()])
i2c.unlock()

# 2. Raw SPI read of the screen chip's ID and status registers.
spi = board.SPI()
cs = digitalio.DigitalInOut(board.D9)
dc = digitalio.DigitalInOut(board.D10)
cs.switch_to_output(value=True)
dc.switch_to_output(value=True)
while not spi.try_lock():
    pass
spi.configure(baudrate=1000000)
for reg in (0x04, 0x09, 0x0A, 0x0C, 0xD0):
    buf = bytearray(4)
    cs.value = False
    dc.value = False
    spi.write(bytes([reg]))
    dc.value = True
    spi.readinto(buf)
    cs.value = True
    print("DIAG spi reg", hex(reg), [hex(b) for b in buf])
spi.unlock()
cs.deinit()
dc.deinit()

# 3. Normal start-up, slow bus, then fill the screen with solid colours.
bus = FourWire(spi, command=board.D10, chip_select=board.D9, baudrate=8000000)
display = HX8357(bus, width=480, height=320)
bitmap = displayio.Bitmap(480, 320, 1)
palette = displayio.Palette(1)
group = displayio.Group()
group.append(displayio.TileGrid(bitmap, pixel_shader=palette))
display.root_group = group
print("DIAG display started")
while True:
    for name, colour in (("red", 0xFF0000), ("green", 0x00FF00), ("blue", 0x0000FF), ("white", 0xFFFFFF)):
        palette[0] = colour
        print("DIAG showing", name)
        time.sleep(1.5)
