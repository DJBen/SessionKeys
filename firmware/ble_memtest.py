# One-minute check: how much memory does Bluetooth cost on this board?
#
# Copy this file (and padlink.py) to the CIRCUITPY drive. It does not replace
# code.py and changes nothing on the pad. Open the serial console, press
# Ctrl-C to stop the pad's program, press Enter to get the >>> prompt, type
#
#     import ble_memtest
#
# and read the numbers. Press Ctrl-D afterwards to start the pad again.
# What they mean is explained in docs/bluetooth.md ("Memory").

import gc
import os
import time


def free():
    gc.collect()
    return gc.mem_free()


start = free()
print("free at start:            ", start)

# 1. The link module the pad really uses, with a throwaway key.
import padlink

after_import = free()
print("after import padlink:     ", after_import, " cost", start - after_import)

link = padlink.Link("memtest-" + padlink._hex(os.urandom(8)))
after_setup = free()
print("after Bluetooth setup:    ", after_setup, " cost", after_import - after_setup)
if not link._adapter:
    print("Bluetooth did not start; see the 'bluetooth off' line above.")
else:
    # 2. Advertise for 20 seconds, the way the pad does while waiting for the Mac.
    #    A phone's Bluetooth scanner should show "SessKeys" during this time.
    lowest = after_setup
    end = time.monotonic() + 20
    while time.monotonic() < end:
        link.read_lines()
        lowest = min(lowest, gc.mem_free())
        time.sleep(0.05)
    after_advertising = free()
    print("after 20 s of advertising:", after_advertising,
          " cost", after_setup - after_advertising, " lowest seen", lowest)
    link._adapter.stop_advertising()
    print("TOTAL cost of Bluetooth:  ", start - after_advertising, "bytes")

# 3. For comparison only: the adafruit_ble library, if it happens to be in /lib.
try:
    before = free()
    from adafruit_ble import BLERadio                                   # noqa: F401
    from adafruit_ble.advertising.standard import ProvideServicesAdvertisement  # noqa: F401
    from adafruit_ble.services.nordic import UARTService                # noqa: F401
    print("adafruit_ble imports cost:", before - free(), "bytes (not used by the pad)")
except ImportError:
    print("adafruit_ble is not installed (fine: the pad does not use it).")
except MemoryError:
    print("adafruit_ble does not even fit in memory here.")
