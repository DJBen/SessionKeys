# SessionKeys

A small desk pad for [Claude Code](https://claude.com/claude-code). It sits beside your keyboard, shows what your current
session is doing, and gives you two keys and a touch screen to act on it:
hold to talk, jump to the session, approve or deny, answer, stop.

<p align="center">
  <img src="mac/SessionKeys/Resources/Assets.xcassets/AppIcon.appiconset/icon_256x256.png" width="128" alt="SessionKeys app icon">
</p>

It has two halves:

- **The pad**: an Adafruit Feather with a 3.5" touch screen and two
  mechanical keys, running CircuitPython.
- **The Mac app**: a menu bar app that reads your Claude sessions and talks
  to the pad over USB or Bluetooth.

> **Status.** A working personal build, version 0.1.0. The pad and the app are
> in daily use on one desk. Battery life has not been measured, the case has
> not been printed, and nothing has been tried on a second Mac or a second pad.

## Contents

- [What it does](#what-it-does)
- [What you need](#what-you-need)
- [Build the pad](#build-the-pad)
- [Install the Mac app](#install-the-mac-app)
- [Using it](#using-it)
- [Permission requests on the pad](#permission-requests-on-the-pad)
- [Bluetooth and security](#bluetooth-and-security)
- [Battery and the screen light](#battery-and-the-screen-light)
- [Troubleshooting](#troubleshooting)
- [Repository layout](#repository-layout)
- [Development](#development)
- [Privacy](#privacy)
- [Credits and licence](#credits-and-licence)

## What it does

The screen's main page changes by itself to match the session:

| Scene | Colour | When | What you can do |
|---|---|---|---|
| Work | Blue | Claude is running | See the phase, the current tool and progress; tap STOP |
| Ask | Amber | Claude is waiting on you | Read the question; tap an answer |
| Done | Green | The turn finished | See the result, files and lines changed |
| Trouble | Red | No activity for a while | |
| Idle | Violet | Nothing recent | A clock and the last result |
| Talk | Pink | The talk key is held | |
| Draft | Teal | Text is waiting in Claude's prompt box | Tap CLEAR or SEND |

Tabs along the bottom give four more pages: **Read** (Claude's whole answer),
**Plan** (the session's task list), **Steps** (recent tool calls) and
**Queue** (your other sessions; tap one to open it). The pad returns to the
main page when Claude asks something, finishes or gets stuck.

On the **Read** page, drag a finger up or down the text to scroll, or tap the
lower half of the text for the next screenful and the upper half for the one
before. A marker on the right edge shows how far through the answer you are.
The answer stays on the Mac; the pad holds only the nine lines on screen and
asks for others as you scroll, so a long answer costs the pad no extra
memory. Over Bluetooth those lines travel hidden, like the prompt box text.

The two keys:

| Key | Press | Light |
|---|---|---|
| Talk (top) | Hold to dictate. The app holds the Fn key for you, so macOS dictation runs while the key is down. | Follows the session's colour; pink while held |
| Jump (bottom) | Brings Claude to the front on the current session and puts the cursor in the prompt box. If text is already waiting there, sends it. | Flashes when a turn finishes or Claude needs you |

The key lights keep showing the session's state when the screen is dark.

## What you need

**For the pad**

| Part | Adafruit product |
|---|---|
| Feather nRF52840 Express | [4062](https://www.adafruit.com/product/4062) |
| 3.5" TFT FeatherWing V2 (480 x 320, resistive touch) | [3651](https://www.adafruit.com/product/3651) |
| 2 x NeoKey CHOC socket breakout | [5756](https://www.adafruit.com/product/5756) |
| 2 x Kailh CHOC switches and keycaps | |
| LiPo battery with a JST-PH plug (optional; 400 mAh is in use) | |
| USB-C data cable, hook-up wire, soldering iron | |

**For the Mac**

- macOS 26 or later.
- The Claude desktop app, with Claude Code sessions.
- macOS dictation set to start with the Fn key, if you want the talk key
  (System Settings > Keyboard > Dictation).

## Build the pad

### 1. Wire it

The Feather plugs into the back of the FeatherWing, which carries the screen
and the touch controller. Only the keys and one optional wire are added:

| From | To (Feather pin) | Purpose |
|---|---|---|
| Jump key switch | `D11` and `GND` | Bottom key |
| Talk key switch | `D12` and `GND` | Top key |
| Key lights, data in of the first NeoKey | `A0` | Both lights, chained: jump is light 0, talk is light 1 |
| Key lights, power | `3V` and `GND` | |
| FeatherWing `LITE` pad (optional) | `A1` | Lets the pad dim its screen on battery |
| LiPo battery (optional) | Feather JST socket | |

The screen uses the pins the FeatherWing already claims (SPI, `D9`, `D10`) and
the touch controller uses I2C.

### 2. Load the firmware

1. Install [CircuitPython 10](https://circuitpython.org/board/feather_nrf52840_express/) on the Feather.
2. Copy these libraries into `lib/` on the `CIRCUITPY` drive, from the
   [Adafruit library bundle](https://circuitpython.org/libraries):
   `adafruit_hx8357`, `adafruit_tsc2007`, `neopixel`.
3. Copy `firmware/boot.py`, `firmware/code.py` and `firmware/padlink.py` to
   the drive.
4. Press the reset button once. `boot.py` adds the second USB serial channel
   the Mac app uses, and that only takes effect after a full reset.

On macOS, copy without extended attributes so the small drive does not fill
with hidden files:

```bash
cp -X firmware/boot.py firmware/code.py firmware/padlink.py /Volumes/CIRCUITPY/ && sync
```

### 3. Optional settings

These go in `settings.toml` on the `CIRCUITPY` drive:

| Setting | Meaning |
|---|---|
| `SESSIONKEYS_BLE_KEY` | The shared Bluetooth key. The Mac app writes this for you when you pair. Without it, Bluetooth stays off. |
| `SESSIONKEYS_BACKLIGHT = "A1"` | The pin wired to `LITE`. Without it, the screen stays at full brightness. |

If touches land in the wrong place, `firmware/touch_cal.py` helps you find
the calibration numbers for your screen.

## Install the Mac app

1. Download the disk image from the
   [latest release](https://github.com/DJBen/SessionKeys/releases/latest) and
   drag SessionKeys to Applications. It is signed and notarized, for Apple
   Silicon and Intel.
   From version 0.2.1 the app keeps itself up to date: it looks for a new
   version about once a day, and Settings has a **Check Now** button.
2. Open it. Set-up walks through four steps:
   - **Accessibility**: needed to hold Fn for the talk key and to read the
     start of Claude's prompt box. System Settings opens with a helper that
     lets you drag the app into the list.
   - **Bluetooth**: only needed to use the pad without a cable. Choose "USB
     Only" to skip it.
   - **Pair**: with the pad plugged in, the app writes a shared key to the
     pad's `settings.toml`. Press the pad's reset button once afterwards.
   - **Done**: optionally switch on "Open at login".
3. The app then lives in the menu bar. Its icon is the pad: outlined while
   searching, filled when connected, with a dot when a session needs you.

Settings (from the menu bar panel) lets you choose the link (automatic, USB
or Bluetooth), switch sounds off, pair again, and copy the permission hook.

## Using it

- **Dictate a prompt.** Click into Claude, hold the talk key, speak, release.
  Press the jump key (or tap SEND) to send what you dictated.
- **From another app.** Press the jump key: Claude comes forward with the
  cursor in the prompt box, ready for the talk key.
- **Answer a question.** When a turn ends with suggested replies, they appear
  as buttons on the amber page.
- **Stop a turn.** Tap STOP on the blue page.
- **Switch sessions.** Open the Queue tab and tap a session.

## Permission requests on the pad

Optionally, Claude Code can ask the pad when it wants permission for a tool.
The request appears on the amber page with ALLOW and DENY buttons.

The app never edits your Claude settings. In Settings, under "Approve from
the Pad", "Copy Settings" puts these
lines on the clipboard for you to add to `~/.claude/settings.json`:

```json
"hooks": {
  "PermissionRequest": [
    {
      "hooks": [
        {
          "type": "command",
          "command": "'/Applications/SessionKeys.app/Contents/MacOS/SessionKeys' --permission-hook",
          "timeout": 120
        }
      ]
    }
  ]
}
```

If the app is not running or nobody answers on the pad, Claude's normal
permission prompt appears as usual.

## Bluetooth and security

Over Bluetooth the pad offers a Nordic UART Service, the usual "serial port
over Bluetooth". Because a nearby stranger could otherwise connect to it:

- The pad believes nothing until the other side proves it knows the shared
  key (a challenge and response with HMAC-SHA256).
- After that, every line in both directions carries a counter and a keyed
  checksum, so lines cannot be forged or replayed.
- Text from your prompt box travels hidden, not in the clear.
- The key lives in `~/.sessionkeys/ble_key` on the Mac and in `settings.toml`
  on the pad. It only ever moves between them over the USB cable.

When the pad is plugged in, the app prefers USB. Details, measurements and
what is still untested are in [docs/bluetooth.md](docs/bluetooth.md).

## Battery and the screen light

On battery, with the `LITE` wire fitted, the pad saves power:

| After | Screen |
|---|---|
| 30 seconds without a key or touch | Dims to about an eighth |
| 5 minutes | Goes dark |

Any key or touch wakes it, and so does a new question or request from Claude.
From dark, the first press only wakes the screen. On USB power the screen
stays bright. A gauge in the top-right corner shows the battery level.

With a 400 mAh cell, expect a few hours of bright use. That figure is an
estimate, not a measurement.

## Troubleshooting

| What you see | What to try |
|---|---|
| The menu bar panel says "Searching" | Check the cable carries data, or that the pad is switched on and paired for Bluetooth. Press reset on the pad. |
| The talk key does nothing | Grant Accessibility (the panel shows "Accessibility is off"). Check that Fn starts dictation in System Settings. |
| The pad shows "No session" for a second now and then on Bluetooth | The radio link dropped and was re-made. Move the pad closer and keep the battery and wires away from the Feather's antenna (the end opposite the USB socket). The log records the signal strength before each drop. |
| The screen never dims | Dimming needs the `LITE` wire and `SESSIONKEYS_BACKLIGHT`, and only happens on battery. |
| "Could Not Pair" | Unplug the pad, plug it back in, and try again once the `CIRCUITPY` drive appears. |
| After changing `boot.py` nothing changes | Press reset; a soft reload is not enough. |

The app's log is `~/Library/Logs/SessionKeys/SessionKeys.log`. The pad prints
its own notes on its USB console.

## Repository layout

| Folder | What is in it |
|---|---|
| `firmware/` | The pad's CircuitPython code: `boot.py`, `code.py` (screen, keys, touch), `padlink.py` (USB and Bluetooth link), plus test and diagnostic scripts |
| `mac/` | The Mac app (Swift, SwiftUI). See [mac/README.md](mac/README.md) |
| `host/` | The earlier Python helper the app replaced. Kept for reference; do not run it alongside the app |
| `case/` | A draft 3D-printed case in OpenSCAD. Not yet printed; see [case/README.md](case/README.md) |
| `docs/` | [bluetooth.md](docs/bluetooth.md): the Bluetooth link in detail |
| `scripts/` | The Mac release script |
| `tests/` | Checks for the pad's link code that run without the pad |

## Development

**Mac app.** Needs Xcode 26 or later and [XcodeGen](https://github.com/yonaskolb/XcodeGen).

```bash
cd mac && xcodegen generate
```

```bash
xcodebuild -project mac/SessionKeys.xcodeproj -scheme SessionKeys -destination 'platform=macOS' test
```

Copy `mac/Config/Local.xcconfig.example` to `Local.xcconfig` and put your own
team in it; otherwise macOS forgets the Accessibility permission after every
rebuild. More commands are in [mac/README.md](mac/README.md).

**Pad link tests**, without the pad:

```bash
python3 tests/test_link.py
```

**Releasing the Mac app** (Developer ID certificate and an App Store Connect
key required; see `.env.template`):

```bash
scripts/release-macos.sh 0.2.1 --publish-github
```

**How the two halves talk.** The app sends one line of JSON per update with
the session's view; the pad answers with short lines such as `J` (jump),
`PTT1`/`PTT0` (talk key down/up) and a heartbeat every two seconds. The full
list is at the top of `firmware/code.py`.

## Privacy

- Everything stays on your Mac and the pad. The app's only network
  connection is to GitHub, to look for a new version of itself; nothing
  about you or your sessions is sent.
- It reads Claude's local session files to build what the pad shows.
- Text from Claude's prompt box is shown on the pad but never written to the
  log or to disk.

## Credits and licence

- Hardware and CircuitPython libraries by [Adafruit](https://www.adafruit.com).
- The Accessibility step uses [Permiso](https://github.com/zats/permiso).
  That repository has no licence file at the pinned revision; check with its
  author before redistributing the app.
- This repository does not have a licence yet, so all rights are reserved
  until one is added.

SessionKeys is a personal project and is not affiliated with or endorsed by
Anthropic.
