# Which Feather pins are joined to each other right now?
# Drives each pin low in turn and lists every other pin that follows it.

import time

import board
import digitalio
import displayio

displayio.release_displays()
try:
    board.SPI().deinit()
except Exception:
    pass

NAMES = ["A1", "A2", "A3", "A4", "A5", "SCK", "MOSI", "MISO", "RX", "TX", "D2",
         "D5", "D6", "D9", "D10", "D11", "D12", "D13"]
pins = {}
for n in NAMES:
    p = digitalio.DigitalInOut(getattr(board, n))
    p.switch_to_input(pull=digitalio.Pull.UP)
    pins[n] = p
time.sleep(0.05)
print("MX idle-low pins:", [n for n in NAMES if not pins[n].value])
for n in NAMES:
    pins[n].switch_to_output(value=False)
    time.sleep(0.02)
    followers = [m for m in NAMES if m != n and not pins[m].value]
    if followers:
        print("MX", n, "low ->", followers)
    pins[n].switch_to_input(pull=digitalio.Pull.UP)
    time.sleep(0.02)
print("MX done")
while True:
    time.sleep(1)
