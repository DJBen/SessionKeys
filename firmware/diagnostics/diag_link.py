# Joint tester. Uses one jumper wire to prove each screen pin's solder joint.
#
# Keep one end of a jumper in the spare socket beside pin 12 (known good).
# Touch the other end into the spare socket beside the pin being tested.
# Both key lights: blue = waiting, green = that joint is good.
# Results also print to the USB serial port.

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
pixels.fill((0, 0, 40))

source = digitalio.DigitalInOut(board.D12)
source.switch_to_output(value=True)

NAMES = ["D11", "D10", "D9", "SCK", "MOSI", "MISO"]  # D11 is the known-good control
pins = {}
for name in NAMES:
    p = digitalio.DigitalInOut(getattr(board, name))
    p.switch_to_input(pull=digitalio.Pull.UP)
    pins[name] = p


def linked(p):
    # A linked pin follows the source low and high, several times in a row.
    for _ in range(4):
        source.value = False
        time.sleep(0.002)
        if p.value:
            source.value = True
            return False
        source.value = True
        time.sleep(0.002)
        if not p.value:
            return False
    return True


passed = []
current = None
print("LINK ready")
while True:
    now = None
    for name in NAMES:
        if linked(pins[name]):
            now = name
            break
    if now != current:
        current = now
        if now:
            if now not in passed:
                passed.append(now)
            print("LINK ok", now, "| passed so far:", passed)
            pixels.fill((0, 80, 0))
        else:
            print("LINK none")
            pixels.fill((0, 0, 40))
    time.sleep(0.05)
