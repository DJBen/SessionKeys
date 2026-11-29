# SessionKeys

A small desk pad that shows the status of the current Claude Code session and
lets you act on it: jump to it, push-to-talk, approve or deny, answer, stop.

When text is waiting in Claude's prompt box (typed or dictated) and Claude is
in front, the pad shows the start of it with CLEAR and SEND buttons; the jump
key sends it too.

- `firmware/` runs on an Adafruit Feather nRF52840 Express (CircuitPython 10)
  seated on a 3.5" TFT FeatherWing V2, with two NeoKey CHOC breakouts
  (lights on A0, keys on D11 and D12). Copy `boot.py`, `code.py` and
  `padlink.py` to the `CIRCUITPY` drive.
- `mac/` is the menu bar app for the Mac (Swift). It replaces the Python
  helper below; see `mac/README.md`.
- `host/` is the earlier Python helper for the Mac. `sessionkeys.py` is the helper that reads session
  state and talks to the pad over USB serial or Bluetooth (`--auto` picks
  whichever is available). `permission_hook.py` is an optional Claude Code
  PermissionRequest hook.
- `docs/bluetooth.md` covers the Bluetooth link: set-up, the shared key, the
  macOS permission and its launcher app, what was measured, and what is still
  untested. `python3 tests/test_link.py` runs its checks without the pad.
- The pad runs from a LiPo battery on the Feather's JST socket and shows a
  battery gauge in the top-right corner of the screen.
