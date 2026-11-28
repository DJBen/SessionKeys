# SessionKeys

A small desk pad that shows the status of the current Claude Code session and
lets you act on it: jump to it, push-to-talk, approve or deny, answer, stop.

- `firmware/` runs on an Adafruit Feather nRF52840 Express (CircuitPython 10)
  seated on a 3.5" TFT FeatherWing V2, with two NeoKey CHOC breakouts
  (lights on A0, keys on D11 and D12). Copy `boot.py` and `code.py` to the
  `CIRCUITPY` drive.
- `host/` runs on the Mac. `sessionkeys.py` is the helper that reads session
  state and talks to the pad over USB serial. `permission_hook.py` is an
  optional Claude Code PermissionRequest hook.
