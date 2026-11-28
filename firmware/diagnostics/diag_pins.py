# Pin diagnostic: looks for solder bridges between neighbouring Feather pins
# and for signs that each screen pin actually reaches the screen board.
# Copy to CIRCUITPY as code.py to run. Results print to the USB serial port.

import time

import board
import digitalio
import displayio

displayio.release_displays()
try:
    board.SPI().deinit()  # free SCK/MOSI/MISO left claimed by an earlier screen program
except Exception:
    pass

NAMES = ["SCK", "MOSI", "MISO", "D5", "D6", "D9", "D10", "D11", "D12", "A5", "RX"]
pins = {}
for name in NAMES:
    p = digitalio.DigitalInOut(getattr(board, name))
    p.switch_to_input(pull=digitalio.Pull.UP)
    pins[name] = p


def all_inputs(pull):
    for p in pins.values():
        p.switch_to_input(pull=pull)
    time.sleep(0.02)


# 1. What does each pin read when gently pulled down, then gently pulled up?
#    A pin that stays high against a pull-down is held up by the screen board.
all_inputs(digitalio.Pull.DOWN)
down = {n: int(p.value) for n, p in pins.items()}
all_inputs(digitalio.Pull.UP)
up = {n: int(p.value) for n, p in pins.items()}
for n in NAMES:
    print("DIAG rest", n, "pulldown->", down[n], "pullup->", up[n])

# 2. Bridge test: drive one pin low, see whether any other pin follows it.
for n in NAMES:
    all_inputs(digitalio.Pull.UP)
    pins[n].switch_to_output(value=False)
    time.sleep(0.02)
    followers = [m for m in NAMES if m != n and not pins[m].value and up[m] == 1]
    print("DIAG drive-low", n, "followers:", followers)
    pins[n].switch_to_input(pull=digitalio.Pull.UP)


# 3. Bit-banged read of a screen register with MISO pulled down, then up.
#    If the screen drives MISO, both reads agree. If not, they follow the pull.
def bitbang_read(reg, pull):
    sck, mosi, miso, cs, dc = pins["SCK"], pins["MOSI"], pins["MISO"], pins["D9"], pins["D10"]
    sck.switch_to_output(value=False)
    mosi.switch_to_output(value=False)
    cs.switch_to_output(value=True)
    dc.switch_to_output(value=True)
    miso.switch_to_input(pull=pull)
    cs.value = False
    dc.value = False
    for bit in range(7, -1, -1):
        mosi.value = bool((reg >> bit) & 1)
        sck.value = True
        sck.value = False
    dc.value = True
    out = []
    for _ in range(2):
        v = 0
        for _ in range(8):
            sck.value = True
            v = (v << 1) | int(miso.value)
            sck.value = False
        out.append(hex(v))
    cs.value = True
    return out


for reg in (0x0A, 0x0C, 0x04):
    print("DIAG read", hex(reg), "pulldown:", bitbang_read(reg, digitalio.Pull.DOWN),
          "pullup:", bitbang_read(reg, digitalio.Pull.UP))

print("DIAG done")
while True:
    time.sleep(1)
