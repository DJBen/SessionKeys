# Runs once at power-up, before code.py.
# Adds a second USB serial channel used only for talking to the Mac helper,
# so its messages never mix with CircuitPython's own console output, and
# makes the pad appear as a USB keyboard for the push-to-talk key.
# A change here only takes effect after a full reset of the board.

import usb_cdc
import usb_hid
import usb_midi

# Keyboard only: the push-to-talk key is sent to the Mac as a held key.
usb_hid.enable((usb_hid.Device.KEYBOARD,))
usb_midi.disable()
usb_cdc.enable(console=True, data=True)
