# Two-phase check of the screen's command/data line (Feather pin 10).
# Everything is sent slowly by hand-toggled pins.
#
#   RED lights   "display on" is sent properly, as a command.
#                Expect static. This is the control.
#   BLUE lights  "display on" is sent marked as data, which a healthy screen
#                must ignore. Expect plain white.
#                Static here means the screen cannot tell data from commands,
#                so pin 10 is not reaching it.
# Lights off between phases while the screen resets to white.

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


sck, mosi = out(board.SCK, False), out(board.MOSI, False)
cs, dc = out(board.D9, True), out(board.D10, True)


def send(byte, is_command):
    cs.value = False
    dc.value = not is_command
    for bit in range(7, -1, -1):
        mosi.value = bool((byte >> bit) & 1)
        sck.value = True
        sck.value = False
    cs.value = True
    dc.value = True


def reset_and_sleep_out():
    pixels.fill((0, 0, 0))
    send(0x01, True)
    time.sleep(2.0)
    send(0xB9, True)
    for b in (0xFF, 0x83, 0x57):
        send(b, False)
    time.sleep(0.5)
    send(0x11, True)
    time.sleep(0.5)


while True:
    reset_and_sleep_out()
    print("DCLINE red: display-on as command")
    pixels.fill((80, 0, 0))
    send(0x29, True)
    time.sleep(6)

    reset_and_sleep_out()
    print("DCLINE blue: display-on as data")
    pixels.fill((0, 0, 80))
    send(0x29, False)
    time.sleep(6)

    # Control: nothing is sent after sleep-out. Expect plain white. Static here
    # would mean the screen turns itself on, which would void the blue result.
    reset_and_sleep_out()
    print("DCLINE white: nothing sent")
    pixels.fill((40, 40, 40))
    time.sleep(6)
