# SessionKeys over Bluetooth

Status: **a prototype that has never touched the pad or a radio.** The logic
is tested on the Mac with stand-ins; everything about the real board, the real
radio and macOS permissions is still to be tried. The last two sections say
exactly what is checked and how to try the rest safely.

## The design in one minute

- The pad keeps its USB serial link exactly as it is. Bluetooth is an extra
  that is **off until you put a key in the pad's `settings.toml`**.
- With a key, the pad advertises a "Nordic UART Service", the usual way to get
  a serial port over Bluetooth Low Energy. The same lines of text travel over
  it as over USB (`{"v":...}`, `PTT1`, `A <id>`, `H0` ...).
- A Bluetooth device is believed only after it proves it knows the key. While
  such a Mac is connected, the pad talks to it and ignores USB. When it
  disconnects, the pad goes back to USB and starts advertising again.
- On the Mac, `host/sessionkeys.py` now talks to the pad through
  `host/transport.py`. USB is still the default and still uses only the
  standard library. `--ble` uses Bluetooth; `--auto` uses USB when the cable is
  in and Bluetooth when it is not.
- The radio work on the Mac is done by a small separate program,
  `host/ble_bridge.py`, which uses the `bleak` library. The helper starts it
  and exchanges lines with it. If Bluetooth misbehaves, only the bridge dies;
  the helper logs why and carries on.

Files: `firmware/padlink.py` (new, the pad's link), `firmware/code.py` (now
uses it), `firmware/ble_memtest.py` (memory check), `host/transport.py`,
`host/ble_bridge.py`, `tests/test_link.py`.

## Memory

This was the main worry: the pad has about 42 KB free.

- The pad code does **not** use the `adafruit_ble` library. It calls the
  built-in `_bleio` module directly. Compiled, the parts of `adafruit_ble`
  needed for a UART service come to about 18.9 KB of bytecode (nine files,
  measured with `mpy-cross`), which would have to sit in RAM. `padlink.py`
  compiles to about 3.3 KB.
- On top of that the pad allocates a 1 KB receive buffer, two 255-byte
  advertising buffers (CircuitPython does this itself on the first
  advertisement) and a handful of small objects.
- The Bluetooth radio stack's own memory is set aside when CircuitPython is
  built, outside the 42 KB, so switching the radio on does not take from it.
- **Estimate: 5 to 8 KB in total**, leaving roughly 34 to 37 KB. That is an
  estimate from file sizes and source reading, not a measurement.
  `ble_memtest.py` gives the real number in one minute (test plan, step 2).
- With no key in `settings.toml` the only cost is the 3 to 4 KB of code; no
  radio objects are created.
- If setting up Bluetooth fails for any reason, including running out of
  memory, the pad prints `bluetooth off: ...` and runs on USB as before.

## How fast is a key press?

Bluetooth Low Energy devices only talk at fixed moments, one "connection
interval" apart. A key press waits for the next such moment.

- CircuitPython asks the Mac for a **15 ms** interval as soon as it connects
  (this is in its source). The Mac decides. If it agrees, a press waits 0 to
  15 ms, about 8 ms on average. If it refuses, the interval stays at whatever
  macOS chose; people report around 30 ms, which I could not confirm.
- The pad prints the real value on its USB console when the Mac connects:
  `bluetooth: Mac connected, interval 15.0 ms, packet 180 bytes`.
- Everything else is as on USB: the key's 20 ms debounce, the pad's loop, the
  helper. So expect push-to-talk to start roughly 10 to 30 ms later than on
  the cable. That should not be noticeable for dictation, but it has to be
  tried.
- A lost packet is resent by the radio automatically at the next interval, so
  `PTT0` is not lost while the link is up. If the link itself dies while the
  key is held, three things release Fn: the bridge reports the disconnect at
  once; over Bluetooth the pad sends a heartbeat every half second while the
  key is held and the helper lets go of Fn after 2 silent seconds; and the
  old rule (8 silent seconds means reconnect) still applies.

## Splitting lines into packets

One Bluetooth packet carries 20 bytes by default and usually about 180 once
the Mac and pad have agreed on a bigger size (the "MTU"). A status line is a
few hundred bytes, so:

- Both sides cut what they send into pieces no larger than the agreed size,
  capped at 180 bytes. The bridge asks `bleak` for the size before each line.
- Both sides glue pieces back together and only act on text that ends in a
  newline, so it does not matter where the cuts fall.
- Mac to pad pieces are sent "with response": the pad's radio confirms each
  one before the next goes out. Slower (a status line takes a few intervals)
  but nothing is dropped. Pad to Mac lines are notifications, the fast kind.
- If the pad's 1 KB buffer ever overflows while the screen is redrawing, the
  damaged line fails its check and is ignored; the helper repeats the state
  every 2 seconds anyway.

## Security

The pad can approve Claude Code permission requests, so a stranger in radio
range (tens of metres) must not be able to pretend to be the pad or the Mac.

**What Bluetooth's own pairing offers here.** CircuitPython on the nRF52840
can pair and remember the pairing ("bonding"), but its source fixes the
pairing to the weakest kind: no passkey, no confirmation, no modern "LE Secure
Connections". Anyone nearby can pair the same way, so it encrypts but does not
prove who is on the other end. On the Mac, `bleak` cannot start or control
pairing at all (macOS decides on its own). There is one more catch: once the
pad has any bonded computer, CircuitPython switches on its own "BLE workflow"
on the next boot, which lets that bonded device rewrite the pad's files over
the air.

**Recommendation, and what the prototype does: a shared secret checked by the
programs themselves, no pairing.**

- `python3 host/sessionkeys.py --ble-key` makes a random key, stores it in
  `~/.sessionkeys/ble_key` (readable only by you) and prints the line to add
  to the pad's `settings.toml`. The key travels over the USB cable once, never
  over the air.
- On connecting, each side sends a random number and proves it knows the key
  by returning a keyed checksum (HMAC-SHA256) of both numbers. The pad hangs
  up on anything that has not done this within 5 seconds.
- After that, every line in both directions carries a counter and a checksum
  made with a key fresh for that connection. A forged, altered or replayed
  line is ignored. This is checked by the tests.
- Until the check passes the pad sends nothing by radio and shows nothing a
  radio device sends.

What this does not do: it does not hide the text. Someone with a radio sniffer
nearby could read session titles and the text of permission requests. They
cannot change them or answer them. A stranger can also keep connecting to make
the pad unavailable over Bluetooth (USB is unaffected). Hiding the text would
need encryption on top; `aesio` is built into the board if that is wanted
later.

Also recommended, one more line in `settings.toml` on the pad:
`CIRCUITPY_BLE_WORKFLOW = false`. It turns off CircuitPython's own
over-the-air file access for good. (It is normally off anyway unless the reset
button is pressed during the blue blink at start-up.)

## macOS permission

macOS only lets a program use Bluetooth if the app "responsible" for it has
permission, and it kills (signal 6) a program whose app does not even declare
that it wants Bluetooth.

- **Run from Terminal:** Terminal is the responsible app. The first run shows
  "Terminal would like to use Bluetooth". Allow it, or switch it on later in
  **System Settings > Privacy & Security > Bluetooth**.
- **Run by the LaunchAgent:** the responsible app is Homebrew's Python itself.
  Its `Info.plist` on this Mac does not contain the Bluetooth declaration
  (`NSBluetoothAlwaysUsageDescription`; I checked the file). So I expect macOS
  to kill the bridge rather than ask. **This is the biggest open question on
  the Mac side.** If it happens, the helper logs `macOS stopped the Bluetooth
  bridge (signal 6)`, waits 30 seconds between tries, and with `--auto` keeps
  working over USB.
- If it does get killed, the options are, in order of effort: keep the helper
  in a Terminal window while testing; try adding "Python" by hand with the +
  button in the Bluetooth privacy list; or wrap the helper in a small app
  bundle that declares Bluetooth use and start that at login instead. None of
  these has been tried.
- The helper's existing Accessibility permission (for the Fn key) is separate
  and unchanged.

The bridge needs `bleak`. Nothing was installed system-wide. Make a private
environment in the project folder, which the helper finds by itself:

    cd ~/Developments/SessionKeys
    /opt/homebrew/bin/python3 -m venv .venv      # skip if .venv already exists
    .venv/bin/pip install bleak

(`.venv/` is already ignored by git. To use a different Python, set
`SESSIONKEYS_BLE_PYTHON` to its path.)

## Battery notes

- **Which battery:** the Feather has a 2-pin JST-PH socket for a single-cell
  3.7 V LiPo. Adafruit's own cells plug straight in, for example 1200 mAh or
  2500 mAh. **Check the red/black order against the + and - printed next to
  the socket**: batteries from other shops are often wired the other way
  round, and that destroys the charger. The Feather charges the battery
  whenever USB is plugged in (the CHG light shows it). Adafruit's guide does
  not state the charge current; Feathers are usually around 100 to 200 mA, so
  a big cell takes many hours.
- **The backlight is the big consumer.** The FeatherWing feeds its backlight
  straight from the battery or USB through its own booster, not through the
  Feather's 3.3 V regulator. Adafruit publishes no current figure. My estimate
  for six white LEDs at full brightness is 100 to 150 mA, with everything else
  (processor, radio, screen logic, key lights) around 20 to 40 mA. On that
  guess a 2500 mAh cell lasts very roughly 12 to 20 hours with the screen
  always at full brightness, and a 1200 mAh cell half that. Measure before
  relying on it.
- **Dimming needs one wire.** The backlight is controlled by the pad marked
  **LITE** on the FeatherWing (between the Feather headers and the display
  ribbon). It is connected to nothing, so today the backlight is always fully
  on. Pulling LITE low turns it off; a fast on/off signal (PWM) dims it. Wire
  LITE to a free pin such as A1, then in CircuitPython
  `pwmio.PWMOut(board.A1, frequency=500)` and set `duty_cycle` (65535 = full,
  0 = off). Not built or tested here.
- **What to add for real battery use:** dim after a minute without touches or
  changes, switch the backlight off after ten, wake on any key or touch, and
  show the battery level (`board.VOLTAGE_MONITOR`, value times two; about
  4.2 V full, 3.7 V most of the time, 3.3 V nearly empty). With the backlight
  off the pad should run for days. None of this is in the prototype.
- The Bluetooth radio itself is small next to the backlight: on the order of
  a milliamp or less on average (an estimate, not measured).
- The firmware no longer writes to USB when no computer is on the cable, so a
  pad on battery cannot stall on a full USB buffer.

## Test plan for the pad (do these in order; stop at the first surprise)

Nothing below changes how the pad works today until step 3, and step 3 can be
undone by copying one file back.

**1. On the Mac only (2 minutes).** In the project folder on this branch:
`python3 tests/test_link.py`. Expect `OK` at the end.

**2. Memory check (5 minutes).** Copy `firmware/padlink.py` and
`firmware/ble_memtest.py` onto the CIRCUITPY drive. They sit next to
`code.py` and do nothing by themselves. Open the pad's console:
`ls /dev/cu.usbmodem*` shows two names; use the first one:
`screen /dev/cu.usbmodemXXXX1 115200`. Press Ctrl-C, then Enter, to get
`>>>`. Type `import ble_memtest`. It takes 20 seconds; during that time a
phone's Bluetooth scanner app should list "SessKeys". Write down the
`TOTAL cost of Bluetooth` line. Press Ctrl-D to restart the pad, and leave
`screen` with Ctrl-A, then K, then Y.
*Good:* a total under about 10,000 bytes. *Stop and report:* a
`bluetooth off` line, or a much larger number.

**3. New firmware, still on USB (5 minutes).** On the CIRCUITPY drive, copy
`code.py` to `code_usb_backup.py`. Then copy the new `firmware/code.py` over
`code.py` (`padlink.py` is already there from step 2). The pad restarts. With
no key set, Bluetooth stays off. Check that everything works as before with
the helper you already run, and read the `free memory:` line on the console:
expect it within about 4,000 bytes of the old value.
*To undo:* copy `code_usb_backup.py` back over `code.py`.

**4. Make the key (2 minutes).** `python3 host/sessionkeys.py --ble-key`.
Add the printed line to `settings.toml` on CIRCUITPY (create the file if it
does not exist), plus `CIRCUITPY_BLE_WORKFLOW = false` on its own line. Press
the pad's reset button once. The console's `free memory` line should now be
lower by roughly the number from step 2.

**5. First Bluetooth connection, from Terminal, cable still in (10 minutes).**
Install `bleak` as shown above. Stop the background helper so two helpers do
not fight: `launchctl bootout gui/$(id -u)/com.sessionkeys.helper`. Then run
`python3 host/sessionkeys.py --ble --verbose` in Terminal and allow Bluetooth
when macOS asks. Expect within a few seconds a log line
`connected on bluetooth, SessionKeys, 180 bytes per packet` (or a smaller
number), and on the pad's console `bluetooth: Mac connected, interval ...`.
Write both down. Then try: the screen follows the session; the jump key; the
talk key (short hold, long hold, double tap); and
`python3 host/permission_hook.py --test` with APPROVE on the touchscreen.

**6. Things that should recover by themselves.** Each time, the log should
show `pad disconnected`, Fn must not stay held, and the link should return
within about ten seconds.
- Turn the Mac's Bluetooth off for ten seconds, then on.
- Close the lid for a minute, then open it.
- Hold the talk key and turn the Mac's Bluetooth off: dictation should stop
  within about two seconds.
- Press reset on the pad.
- Do the off/on about twenty times while watching `free memory` on the pad's
  console: it should not keep falling.

**7. Things that should be refused.**
- With a phone app such as nRF Connect, connect to "SessKeys": the pad's
  console should say `no key from that device, hanging up` after 5 seconds and
  the screen must not change.
- Change one character in `~/.sessionkeys/ble_key` and start the helper: it
  should log `the pad does not have this Mac's key` and never connect. Put the
  character back.

**8. Under the LaunchAgent.** Add `--auto` after the script path in
`~/Library/LaunchAgents/com.sessionkeys.helper.plist` and start it again
(`launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.sessionkeys.helper.plist`).
Unplug the cable (once there is a battery, or power the pad from a USB charger
instead of the Mac). Watch `~/Library/Logs/sessionkeys.log`. If it says
`macOS stopped the Bluetooth bridge (signal 6)`, see "macOS permission".

**9. Battery, later.** Check polarity, plug the battery in with USB still
connected, let it charge, then unplug USB. The pad should carry on over
Bluetooth. Time how long a full charge lasts.

## What is verified and what is only reasoned

**Verified on the Mac (by running it):**
- All Python files compile; the three firmware files also pass MicroPython's
  compiler (`mpy-cross`), which catches most syntax CircuitPython would
  reject. It is not CircuitPython's own compiler.
- `tests/test_link.py`, 30 checks: lines survive any packet cuts; the key
  check; wrong key refused on both sides; forged, altered, replayed and
  cross-connection replayed lines dropped; a stranger gets nothing and is
  hung up on while USB keeps working; USB ignored while a trusted Mac is
  connected and used again afterwards; advertising restarts after every
  disconnect; radio errors and a failed set-up never stop the pad's loop; the
  helper's loop still releases Fn on disconnect and reconnects after 8 silent
  seconds; the 2-second Fn release over Bluetooth; the USB transport against
  a pretend serial port; and the helper, the real bridge program and the
  pad's link code working together with a pretend radio, including drop,
  reconnect, a bridge killed with signal 6 and a missing `bleak`.
- The tests found and fixed one real bug: the pad used to throw away the
  Mac's first message if it arrived before the pad noticed the connection.
- `bleak` 3.1.0 installs for Python 3.14 and has the calls the bridge uses.
- `sessionkeys.py --once` still works.

**Read in the CircuitPython 10.3.2 source, not run:**
- `hashlib` (SHA-256) and `aesio` are built into the nRF52840 build.
- Pairing is fixed to no passkey / no secure connections; a bond switches the
  BLE workflow on at the next boot.
- The radio stack's memory is reserved outside the Python heap; the first
  advertisement allocates two 255-byte buffers; a full receive buffer drops
  new bytes; advertising must be stopped before it can be started again;
  notifications are retried when the send queue is full; the board asks for a
  15 ms interval and a 4 second link timeout on connecting.

**Only reasoned or estimated:**
- The 5 to 8 KB memory cost and that it fits beside the display code.
- That macOS accepts the 15 ms interval; the latency figures.
- That the LaunchAgent's Python gets killed for lacking the Bluetooth
  declaration, and which workaround is best.
- All battery numbers.
- That the stand-in radio in the tests behaves like the real one.

**Not tested at all:** anything on the pad; any real Bluetooth traffic; the
real `bleak` path in `ble_bridge.py` (scan, connect, sizes, sleep and wake);
macOS permission prompts; the helper's USB path against the real pad after
the change (only against a pretend port); `--auto` switching with a real
cable; battery operation; the LITE wire.

## Open questions

1. Does Bluetooth work from the LaunchAgent, or only from Terminal?
2. What interval does macOS really grant, and does push-to-talk feel the same?
3. Real free memory after step 4, and does it stay flat over many reconnects?
4. Does the pad's loop ever stall when the Mac vanishes in mid-send? (The
   board retries a notification until its 4 second link timeout.)
5. Is it acceptable that text is readable to a nearby sniffer, or should
   encryption be added?
6. Should the pad show which link is in use (a small "BT" on the band)?
