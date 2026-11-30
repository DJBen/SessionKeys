# SessionKeys for Mac

The menu bar app that connects the SessionKeys pad to the Claude desktop app.
It replaces the Python helper in `host/`: same behaviour, no Python needed.

**Status: version 0.1.0.** In daily use with the real pad over USB and
Bluetooth: set-up, pairing, the talk key and the jump key all work. Not yet
tried on the real pad: the approval hook and opening at login.

## What it does

- Sits in the menu bar. The icon is the pad: outlined while searching, filled
  when connected, with a dot when a session needs you.
- Walks a new user through set-up: Accessibility, Bluetooth, pairing.
- Talks to the pad over USB or Bluetooth and switches by itself.
- Shows the session you are in and opens it in Claude.

## Build

Needs macOS 26, Xcode 26 or later, and [XcodeGen](https://github.com/yonaskolb/XcodeGen).

```bash
cd mac
cp Config/Local.xcconfig.example Config/Local.xcconfig   # then put your team in it
xcodegen generate
xcodebuild -project SessionKeys.xcodeproj -scheme SessionKeys -configuration Release -derivedDataPath build build
```

The app is at `build/Build/Products/Release/SessionKeys.app`. Without a team
in `Local.xcconfig` it is signed to run locally, and macOS forgets its
Accessibility permission after every rebuild.

## Useful commands

```bash
APP=/Applications/SessionKeys.app/Contents/MacOS/SessionKeys
$APP --once                 # print what would be sent to the pad, then exit
$APP --snapshot shots       # draw every screen to PNG files, for design checks
$APP --permission-hook      # the Claude Code PermissionRequest hook (reads stdin)
swift Tools/make_icon.swift SessionKeys/Resources/Assets.xcassets/AppIcon.appiconset
```

## Layout

- `SessionKeys/Engine` - the work: reading sessions, the USB and Bluetooth
  links, the key check, pressing Fn, reading Claude's prompt box.
- `SessionKeys/UI` - the menu bar panel, set-up and Settings, built from the
  small design system in `DesignSystem.swift`.
- `SessionKeys/App` - start-up, windows, and the model the screens observe.
- `SessionKeysTests` - checks the engine against values printed by the Python code.

## Releasing

`scripts/release-macos.sh 0.1.0` builds a universal app, signs it with the
Developer ID certificate, notarises it and leaves a disk image in `dist/`.
Add `--publish-github` to tag the commit and publish a GitHub release with
the notes in `mac/ReleaseNotes/<version>.md`. It needs an App Store Connect
API key in `.env` (see `.env.template`) and `create-dmg`.

The app updates itself with [Sparkle](https://sparkle-project.org). The
script signs the disk image with the Sparkle key and attaches `appcast.xml`
to the release; installed copies read that file from the newest release
about once a day, and Settings has a **Check Now** button. The private key
is in the login Keychain of the Mac that makes releases (Sparkle's default
`ed25519` entry, shared with BotSpeaker); keep a copy before moving to
another Mac, because copies already installed only accept updates signed
with it. Sparkle downloads without signing in, so updates only work while
the repository and its releases are public.

## Notes

- The app and the Python helper in `host/` must not run together: both would
  talk to the pad. Run one or the other.
- The Accessibility step uses [Permiso](https://github.com/zats/permiso). That
  repository has no licence file; ask its author before distributing the app.
- The app never edits `~/.claude/settings.json`. Settings has a button that
  copies the hook lines for you to paste.
- The log is `~/Library/Logs/SessionKeys/SessionKeys.log`. Text from Claude's
  prompt box is never written to it.
