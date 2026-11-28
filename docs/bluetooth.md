# SessionKeys over Bluetooth

Status: **working on the real pad since 2026-11-28.** The pad runs on a
battery with no cable and talks to the Mac over Bluetooth; the helper that
starts at login switches between USB and Bluetooth by itself. What was
measured, and what is still untested, is listed near the end.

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

Files: `firmware/padlink.py` (the pad's link), `firmware/code.py` (uses it),
`firmware/ble_memtest.py` (memory check), `host/transport.py`,
`host/ble_bridge.py`, `host/ble_launcher.c` and `host/make_ble_app.sh` (the
launcher app, see "macOS permission"), `tests/test_link.py`.

## Memory

This was the main worry, and it fits. Measured on the pad:

| State | Free memory |
|---|---|
| USB-only program, before any of this | about 42,000 bytes |
| Bluetooth program, radio on, nothing connected | about 34,000 |
| Connected over Bluetooth, battery gauge included | about 28,000, steady |
| After replacing the label library with the `Text` class (measured on USB, radio on) | about 62,000 |

The last row is the result of a memory review. Measured stage by stage at
start-up, the screen's text labels were the largest cost by far: about 49 KB
of the board's 130 KB, and every change of text asked for a fresh block of up
to 3.6 KB, which is what failed when memory was in small pieces.
`firmware/code.py` now draws text with its own small `Text` class: a grid of
windows onto the built-in font's picture. Changing text only changes which
letter each window shows, so no memory is requested after start-up, and the
`adafruit_display_text` library is no longer loaded.

- The pad code does **not** use the `adafruit_ble` library. It calls the
  built-in `_bleio` module directly. Compiled, the parts of `adafruit_ble`
  needed for a UART service come to about 18.9 KB of bytecode; `padlink.py`
  compiles to about 3.3 KB.
- `ble_memtest.py` on its own measured 1,888 bytes for setting up the radio
  and 544 bytes for 20 seconds of advertising. It cannot measure the cost of
  loading `padlink.py` itself (the board grows its memory pool at that moment,
  so the before/after numbers come out negative).
- With no key in `settings.toml` only the code is loaded; no radio objects
  are created.
- If setting up Bluetooth fails for any reason the pad prints
  `bluetooth off: ...` and runs on USB as before.

**Free memory is not the whole story: it also has to be in one piece.** On
2026-11-28 the pad stopped at start-up with `MemoryError: memory allocation
failed, allocating 1784 bytes` although about 34 KB was free. The program's
table of global names had to grow (from 151 to 223 slots) half-way through
start-up, which needs one unbroken 1.8 KB block, and the screen objects had
already cut the free memory into smaller pieces. It happened on some starts
and not others. The fix is at the very top of `code.py`: it adds and removes
200 spare names so the table reaches its full size while memory is still
empty. If the program ever passes about 220 global names the same error will
come back; raise that number then, or use fewer globals.

Two safety nets were added at the same time. The pad restarts itself after
any error (`supervisor.set_next_code_file(None, reload_on_error=True)`), and
after such a restart it sends the last lines of the error to the Mac, which
logs `the pad restarted itself after an error: ...`.

## How fast is a key press?

Bluetooth Low Energy devices only talk at fixed moments, one "connection
interval" apart. A key press waits for the next such moment.

- **Measured: macOS grants a 30 ms interval.** CircuitPython asks for 15 ms;
  the pad's console reports `bluetooth: Mac connected, interval 30.0 ms,
  packet 509 bytes`. So a press waits 0 to 30 ms, about 15 ms on average.
- Everything else is as on USB: the key's 20 ms debounce, the pad's loop, the
  helper.
- **In use it feels the same as the cable.** Holding the talk key, the double
  tap for hands-free dictation, the jump key and the answer buttons were all
  tried over Bluetooth and reported as fine.
- A lost packet is resent by the radio automatically at the next interval, so
  `PTT0` is not lost while the link is up. If the link itself dies while the
  key is held, three things release Fn: the bridge reports the disconnect at
  once; over Bluetooth the pad sends a heartbeat every half second while the
  key is held and the helper lets go of Fn after 2 silent seconds; and the
  old rule (8 silent seconds means reconnect) still applies.

## Splitting lines into packets

One Bluetooth packet carries 20 bytes by default and more once the Mac and
pad have agreed on a bigger size (the "MTU"). With this Mac they agree on 509
bytes, and the code caps what it uses at 180. A status line is a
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

One thing is hidden: the text waiting in Claude's prompt box, which the pad
shows so a dictated prompt can be checked before sending. Over Bluetooth the
helper mixes it with a keystream made from the connection's key and a fresh
random number (`conceal()` in `host/transport.py`, `reveal()` in
`firmware/padlink.py`), so a sniffer sees only noise for that field. Over USB
it travels as it is.

Also recommended, one more line in `settings.toml` on the pad:
`CIRCUITPY_BLE_WORKFLOW = false`. It turns off CircuitPython's own
over-the-air file access for good. (It is normally off anyway unless the reset
button is pressed during the blue blink at start-up.)

## macOS permission

macOS only lets a program use Bluetooth if the app "responsible" for it
declares that it wants Bluetooth and the user has allowed it. What happens
otherwise depends on how the program was started. All of this was observed on
this Mac:

- **Started from a terminal** (Terminal, or the Claude app's terminal panel):
  the terminal app is responsible. It works once that app is allowed in
  **System Settings > Privacy & Security > Bluetooth**.
- **Started by the LaunchAgent with plain Python:** nothing is killed and
  nothing is asked. macOS just shows the program no devices at all, so the
  log says `pad not found, retrying` for ever while a scan from a terminal
  sees the pad. Homebrew's Python has no Bluetooth declaration, so macOS has
  nothing to put in a permission question.
- **Started from a sandboxed tool** (an assistant's shell command): the
  bridge is killed with signal 6. The helper logs `macOS stopped the
  Bluetooth bridge (signal 6)`.

**The fix in use: a small launcher app.** `host/make_ble_app.sh` builds
`~/.sessionkeys/SessionKeys Bluetooth.app` from `host/ble_launcher.c`. Its
`Info.plist` carries the Bluetooth declaration. The launcher makes that app
responsible for itself and then runs the project's Python with the same
arguments, input and output. `transport.py` starts the bridge through the
launcher whenever it exists. Only the bridge goes through it, so the helper's
Accessibility permission (for the Fn key) is untouched.

The first time the bridge runs this way macOS asks "SessionKeys Bluetooth
would like to use Bluetooth". Allow it once. To change it later: **System
Settings > Privacy & Security > Bluetooth**.

Set-up on a new Mac, or after moving the project folder:

    cd ~/Developments/SessionKeys
    /opt/homebrew/bin/python3 -m venv .venv      # skip if .venv already exists
    .venv/bin/pip install bleak
    sh host/make_ble_app.sh

(`.venv/` is ignored by git. The launcher has the path of `.venv`'s Python
built in, which is why it must be rebuilt after a move. To bypass it, set
`SESSIONKEYS_BLE_PYTHON` to a Python of your choice.)

The LaunchAgent (`~/Library/LaunchAgents/com.sessionkeys.helper.plist`) runs
`host/sessionkeys.py --auto`: USB when the cable is in, Bluetooth when it is
not. Switching takes up to about 10 seconds after the cable is pulled.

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
- **Battery gauge (built).** A small battery symbol sits in a dark chip in the
  top-right corner of every page. White fill = on battery, amber = 20% or
  less, red = 10% or less, green = a computer is on the USB cable. It is read
  from `board.VOLTAGE_MONITOR` every 30 seconds and printed on the console
  with the free memory. While the cable is in it shows the charging voltage,
  so it reads close to 100%; the true level appears after unplugging.
- **Running on a battery is confirmed** (a LiPo on the Feather's JST socket,
  cable out, pad working over Bluetooth). How long a charge lasts has not been
  timed.

## Test plan for the pad (kept for reference; steps 1 to 5, 8 and 9 are done)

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

## What is verified and what is still open

**Verified on the real pad and Mac (2026-11-28):**
- Memory: the figures in "Memory" above.
- A real connection: found in 2 to 5 seconds, key check passed, 30 ms
  interval, 509-byte packets agreed.
- Screen updates, the talk key (hold and double tap), the jump key, answer
  buttons and a reply button, all over Bluetooth, reported as feeling the
  same as USB.
- The pad restarting (new code loaded) and the Mac reconnecting by itself
  within about 10 seconds.
- Battery power with the cable out.
- The login helper in `--auto` mode: USB with the cable in, Bluetooth through
  the launcher app with it out, switching when the cable is pulled.
- The USB path of the rewritten helper loop against the real pad.

**Verified on the Mac by running the tests** (`python3 tests/test_link.py`,
30 checks): lines survive any packet cuts; the key check; a wrong key refused
on both sides; forged, altered and replayed lines dropped; a stranger gets
nothing and is hung up on while USB keeps working; advertising restarts after
every disconnect; radio errors never stop the pad's loop; Fn is released on
disconnect and after 2 silent seconds over Bluetooth; the helper, the real
bridge program and the pad's link code working together with a pretend radio.
The tests found one real bug before the pad was ever involved: the pad used
to throw away the Mac's first message if it arrived early.

**Read in the CircuitPython 10.3.2 source, not run:** pairing is fixed to no
passkey; a bond switches the BLE workflow on at the next boot; the radio
stack's memory is outside the Python heap; notifications are retried while
the send queue is full, up to the 4 second link timeout.

**Still not tested:**
- Mac sleep and wake, and walking out of range and back.
- Turning the Mac's Bluetooth off and on, including while the talk key is
  held.
- Many reconnects in a row while watching free memory.
- A stranger's phone connecting (it should be hung up on after 5 seconds),
  and a wrong key on the Mac. Both are covered only by the tests.
- How long a battery charge lasts.
- The LITE wire for dimming the backlight.

## Open questions

1. **Short drops.** The log shows `bluetooth link dropped: the pad went away`
   followed by a reconnect about 2 seconds later, twice in ten minutes of use,
   with no crash report from the pad. The cause is not known. During a drop
   the screen pauses, and a held talk key would let go early.
2. Does the pad's loop ever stall when the Mac vanishes in mid-send? (The
   board retries a notification until its 4 second link timeout.)
3. Is it acceptable that text is readable to a nearby sniffer, or should
   encryption be added?
4. Should the pad show which link is in use? (The gauge's green fill already
   means "a computer is on the cable".)
