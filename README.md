# KeyTock

[![Tests](https://github.com/TheAliasAlias/keytock/actions/workflows/tests.yml/badge.svg)](https://github.com/TheAliasAlias/keytock/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A native GTK3 keyboard-sound app for Linux Mint / Cinnamon. Every physical key
press plays a short, satisfying sound, with **separate sounds and volumes for
regular keys, Enter, Space and Escape**, plus a **configurable random pitch
range**. Built for Cinnamon Wayland with an X11 fallback — no Electron, no pip
packages, no network access at runtime.

Built with the stack that already ships on Linux Mint: Python 3, GTK 3,
GStreamer (decoding), PipeWire/PulseAudio via `libpulse-simple`, and the
Cinnamon system tray (AppIndicator).

![KeyTock settings window](docs/screenshot.png)

## Features

- **Four independent key categories**
  - Regular keys: everything else on the keyboard
  - Enter: Enter and numpad Enter
  - Space: the space bar
  - Escape: the Escape key
- **Per-category everywhere**
  - Choose a built-in sound or any audio file (WAV, OGG, MP3, FLAC, ...) per category
  - Volume slider per category, 0–100%
  - Master volume, 0–100%
  - **Test** button per row to preview with the current volume and pitch settings
- **Random pitch range**
  - Slider from 0 to ±6 semitones (0.1-step); default ±1.2 semitones; 0 = off
  - Each key press gets a fresh uniformly random pitch offset inside the range
  - Implemented as low-latency varispeed resampling (`factor = 2^(semitones/12)`),
    which raises/lowers pitch naturally like a faster/slower physical click
- **Three built-in sound sets**, synthesized specifically for KeyTock:
  - Mechanical — crisp modern mechanical switch
  - Typewriter — vintage metallic clack; a small bell accompanies Enter
  - Soft laptop — quiet, muted thock
- **Native desktop integration**
  - Cinnamon system tray icon with a quick menu: **Open KeyTock**,
    **Sounds enabled** (one-click pause/resume) and **Quit KeyTock**
  - The tray icon is a **white monochrome glyph on a dark square tile**, so it
    stays visible on dark and light panels. It is the same non-coloured icon
    used for the application menu entry, window icon and in-window header. While
    sounds are disabled the sound waves are replaced by a slash and the tooltip
    becomes "KeyTock — paused"
  - **Remembers custom sounds:** every custom audio file you choose is kept in a
    most-recently-used **Saved custom sounds** section of each row's sound menu,
    so you can switch between your custom setups and the built-in sets without
    picking files again
  - Closing the window hides it to the tray and shows a one-time notification
    pointing to the tray icon; **Quit KeyTock** in the footer or tray stops the
    entire application
  - Optional **Start at login** (launches minimized to the tray)
  - Works on both Cinnamon Wayland (evdev input) and X11 (X RECORD fallback)
- **Private by design**
  - The listener classifies each key press in memory as one of four categories
    and immediately drops the key code. It does **not** log keys, save typed
    text, or make network connections.
  - Built-in sounds are original generated audio, not samples from third-party
    sound packs.

## Contents

- [Quick start](#quick-start) · [Wayland setup](#wayland-one-time-setup-important) · [Install](#install-for-your-user)
- [Using KeyTock](#using-keytock) · [Tray controls](#tray-and-window-behavior) · [Start at login](#start-at-login)
- [Requirements](#requirements) · [Built-in sounds](#built-in-sounds-and-regenerating-them) · [Configuration](#configuration-and-files)
- [Troubleshooting](#troubleshooting) · [Development](#development-and-tests) · [Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md)

## Quick start

```bash
git clone https://github.com/TheAliasAlias/keytock.git
cd keytock
./bin/keytock            # start normally from the checkout
./bin/keytock --debug    # same, with debug logging
./bin/keytock --version
```

Then, for a menu entry and launcher that work from anywhere, run `./install.sh`
(see [Install for your user](#install-for-your-user)).

> **Wayland one-time setup (important)**
>
> Linux Mint 27's Cinnamon session uses Wayland, where apps cannot hear keys
> typed into other windows without extra permission. If KeyTock shows a yellow
> **"Keyboard access needs one-time setup"** banner, run:
>
> ```bash
> sudo usermod -aG input "$USER"
> ```
>
> Then **log out and log back in** (a full logout is required for group changes
> to apply), and start KeyTock again. The banner will turn green:
> "Listening to ...".
>
> On an X11 session, KeyTock uses the X RECORD extension instead and this step
> is not needed.

### Why the `input` group?

Reading global key presses on Wayland means reading `/dev/input/event*`, which
is normally restricted to the `input` group. KeyTock opens devices read-only,
never grabs or writes to them, ignores mouse buttons, and ignores key releases
and auto-repeat events. All it does is ask "is this a regular key, Escape,
Space or Enter?" and play a sound.

Be aware of the trade-off: adding your user to `input` lets *any* program you
run read input devices, just like other Linux key-sound apps that use this
approach. If that matters to you, use KeyTock only on X11, where the X RECORD
fallback requires no group membership; on X11 you can leave the `input` group.

## Install for your user

The installer needs no sudo. It copies the app into `~/.local/share/keytock`,
adds a launcher at `~/.local/bin/keytock`, installs icons and a **KeyTock**
entry in the application menu, and refreshes the desktop/icon caches.

```bash
./install.sh               # install into ~/.local
./install.sh --uninstall   # remove app, launcher, icons, menu entry, autostart entry
```

Settings in `~/.config/keytock/` are kept when uninstalling. If you use a
different prefix during install, set `KEYTOCK_PREFIX` (for example
`KEYTOCK_PREFIX="$HOME/.local" ./install.sh`); the default is the normal
per-user location. Re-run `./install.sh` after changing files in the checkout
to update the installed copy.

## Using KeyTock

### Sound rows

Each row (Regular keys, Enter, Space, Escape) has:

- A **sound button** showing the current sound. Click it to pick one of the
  built-in sets, a previously chosen custom file, or **Choose audio file…**.
  Custom files are stored by absolute path.
  - Every custom file you choose is added to a **Saved custom sounds** list
    (most recently used first, up to 12 entries). The list is shared by all four
    rows, so a file picked for Space can also be selected for Regular keys,
    Enter or Escape.
  - The list is saved in `settings.json` and survives restarts. Selecting a
    built-in sound or another custom file does not remove the saved entry.
  - Duplicate filenames from different folders are disambiguated with their
    parent folder name. A file that has moved or been deleted is marked
    `(missing)`; selecting it shows an error and leaves the current sound alone.
    If the row's current custom file is missing at startup, the button shows
    `(missing)` and that row falls back to the built-in Mechanical sound.
- A **volume slider** for that category.
- A **Test** button that plays a preview regardless of whether sounds are
  paused. The preview uses the current volumes and random pitch range.

Changing a sound validates it immediately; an unreadable or unsupported file
shows an error dialog and leaves the previous sound selected.

### Output & feel

- **Master volume** scales all categories together. Effective gain is
  `master × category` (each slider mapped from 0–100% to amplitude 0–1).
- **Random pitch range** is in semitones, 0–6.0. Every key press draws a new
  offset uniformly in `[-range, +range]` and shifts the sample by
  `2^(offset/12)`. At 0 the hint reads "Every press plays at its original pitch."

### Tray and window behavior

The Cinnamon tray icon has three menu entries:

1. **Open KeyTock** — brings the settings window back to the front.
2. **Sounds enabled** — a check item that instantly pauses or resumes keyboard
   sounds. It is synchronized with the header's **Sounds on** switch.
3. **Quit KeyTock** — stops the listener, audio engine and tray icon and exits
   the entire application.

KeyTock uses one **non-coloured icon family everywhere**: a white keycap with
dark equalizer bars and white sound waves on a dark rounded-square tile. The
tray, application menu, window icon and window hero header all use this same
artwork. The dark tile plus white glyph stays visible on dark or light panels
and is not left to the panel to recolor. While sounds are paused, the tray swaps
in the matching variant with a white slash instead of waves and the tooltip
becomes "KeyTock — paused". Pausing keeps the listener and settings intact.
Closing the window hides it to the tray and shows a one-time notification,
"KeyTock is still running — click the tray icon to pause sounds or quit
KeyTock."

Use **Quit** in the window footer or **Quit KeyTock** in the tray menu to stop
the process completely. If AppIndicator bindings are missing, KeyTock still
runs as a normal window and closing it quits the app.

### Start at login

Ticking **Start at login** writes
`~/.config/autostart/io.github.keytock.KeyTock.desktop` with your installed
launcher and `--minimized`. Unticking removes that file. The checkbox reflects
whether the autostart file exists when KeyTock starts.

## Requirements

Linux Mint's default desktop already includes everything below. On
Debian/Ubuntu/Mint the packages are:

```bash
sudo apt install \
  python3-gi python3-gi-cairo gir1.2-gtk-3.0 \
  gir1.2-ayatanaappindicator3-0.1 python3-xlib \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  libpulse0
```

- **GTK 3 + PyGObject** — settings window and tray menu
- **GStreamer (`Gst`, `GstApp`)** — decodes built-in and custom audio files to
  44.1 kHz mono signed 16-bit PCM. The base plugins provide the decoder
  pipeline and `appsink`; the good plugins supply common WAV/OGG/FLAC/MP3
  decoders. For other formats, install the matching GStreamer codec plugin.
  If GStreamer is missing entirely, KeyTock still plays built-in 16-bit WAV
  files through a small pure-Python WAV fallback; custom files then need WAV.
- **PulseAudio simple API (`libpulse-simple.so.0`)** — low-latency audio output.
  On Cinnamon this talks to PipeWire's PulseAudio compatibility server
  (`pipewire-pulse`) or to PulseAudio if installed.
- **Ayatana AppIndicator 3 (optional)** — tray icon and menu.
- **python3-xlib (optional)** — required only for the X11 X RECORD backend.

No pip packages, no C build step, no network access at runtime.

### Session behavior

| Session | Capture backend | Setup |
| --- | --- | --- |
| Cinnamon Wayland (`XDG_SESSION_TYPE=wayland`) | evdev `/dev/input/event*` | Add user to `input`, log out/in |
| Cinnamon X11 (`XDG_SESSION_TYPE=x11`, or `DISPLAY` set and not Wayland) | X RECORD | None |

KeyTock rescans for keyboards every second, so a keyboard plugged in after
startup is picked up. Only devices advertising `EV_KEY`, `KEY_A` and `KEY_SPACE`
in sysfs are opened. Power/lid/video buttons and mice/touchpads are ignored.
Auto-repeat (evdev value 2) and key releases are ignored, so holding a key
sounds once; each physical press is one sound. Up to 32 sounds overlap, and the
oldest voice is dropped if you somehow exceed that.

## Built-in sounds and regenerating them

`sounds/mechanical`, `sounds/typewriter` and `sounds/soft` each contain
`normal.wav`, `space.wav`, `enter.wav` and `escape.wav` (44.1 kHz, mono, 16-bit).
They are generated procedurally by `tools/generate_sounds.py` from layered
filtered noise bursts and damped resonant modes; each category in each set has
distinct tuning and decay so Space, Enter and Escape sound different from
regular keys.

```bash
python3 tools/generate_sounds.py   # regenerate all 12 WAV files
python3 tools/make_icons.py        # regenerate PNGs for the active and muted SVGs
```

## Configuration and files

| What | Where |
| --- | --- |
| Settings | `~/.config/keytock/settings.json` (honors `XDG_CONFIG_HOME`) |
| Autostart entry | `~/.config/autostart/io.github.keytock.KeyTock.desktop` |
| Installed app | `~/.local/share/keytock/` |
| Launcher | `~/.local/bin/keytock` |
| Menu entry | `~/.local/share/applications/io.github.keytock.KeyTock.desktop` |
| Icons | `~/.local/share/icons/hicolor/{scalable,24x24,...,256x256}/apps/keytock-mono*` (active and paused variants of the monochrome icon) |

`settings.json` stores `enabled`, `master_volume`, `pitch_range`, per-category
`volumes` and `sounds`, the remembered `custom_sounds` list, and `autostart`.
Built-in sounds are stored as `builtin:<preset>/<kind>` so moving the app does
not break them; custom sounds are absolute paths. `custom_sounds` holds up to 12
custom paths in most-recently-used order; invalid entries (non-strings, blanks,
built-in references, duplicates) are dropped on load, and any custom file
currently selected in `sounds` is automatically kept in the list. Invalid or
out-of-range values in the file are clamped or ignored per field on load, and
saves are atomic (write temporary file, then rename).

## Troubleshooting

- **Yellow "Keyboard access needs one-time setup" banner on Wayland** — run
  `sudo usermod -aG input "$USER"`, log out, log back in (`groups` should now
  include `input`; `id -nG` works too), then start KeyTock again. Click **Copy
  command** in the banner to copy the command.
- **X11 session and still no sounds** — install `python3-xlib`. KeyTock's banner
  reports "Listening via X11" when X RECORD is active. On a Wayland session,
  X RECORD only sees XWayland clients, so KeyTock always uses evdev there even
  if `DISPLAY` is set.
- **Red "Audio output isn't available" banner** — check that PipeWire-Pulse or
  PulseAudio is running and your output device is not muted. KeyTock retries on
  the next sound.
- **No sound but green banner** — check the master and per-category volumes,
  that **Sounds on** is enabled, and that a custom file has not gone missing
  (the row would show `(missing)`). Try a **Test** button: it always plays a
  preview, even while sounds are paused.
- **Keys make sounds twice** — you probably have another key-sound app
  (Mechvibes, bucklespring, a desktop key-click setting, etc.) playing its own
  sounds. Stop the other one.
- **Testing backend overrides** — `KEYTOCK_BACKEND=evdev` forces `/dev/input`
  capture, `KEYTOCK_BACKEND=x11` forces X RECORD, and `KEYTOCK_BACKEND=none`
  disables capture. `--debug` prints diagnostic logs (never typed keys).
- **Sounds play once after an idle period, then go silent** — this was a
  PipeWire/PulseAudio prebuffer issue fixed in KeyTock 1.0.1; make sure you are
  running the current version (`./install.sh` again if you installed from an
  older checkout).

## Development and tests

Run the test suite from the project root (stdlib `unittest`, no extra packages):

```bash
python3 -m unittest discover -s tests -v
```

The suite covers key classification, settings validation and persistence,
autostart desktop entries, audio decoding, pitch/volume mixing and clipping,
engine output/failure recovery, sysfs keyboard discovery, evdev event parsing,
FIFO-device key playback, banner/playback logic, remembered custom-sound
validation/order/capping, and bundled monochrome icon and sound assets.
GitHub Actions runs the same suite on every push and pull request
(`.github/workflows/tests.yml`).

For the module map, thread model, input/audio data flow and failure handling,
see [`docs/architecture.md`](docs/architecture.md). Contribution guidance lives
in [`CONTRIBUTING.md`](CONTRIBUTING.md).

Project layout:

```
bin/keytock                 launcher (source checkout or installed)
keytock/
  app.py                    GTK3 window, tray, banner, settings wiring
  audio.py                  GStreamer decode, mixer, PulseAudio sink, engine
  backends.py               evdev (Wayland) and XRecord (X11) listeners
  config.py                 settings model, validation, JSON store, sound refs
  autostart.py              XDG autostart entry management
  keys.py                   four-category key classification
  resources.py              app paths and constants
sounds/<preset>/<kind>.wav  generated built-in sound sets
assets/                     monochrome app/tray icon SVGs and PNG sizes (active and paused)
tools/                      sound and icon generators
data/                       desktop-entry template
docs/                       screenshot and architecture notes
tests/                      unittest suite
.github/workflows/          CI test workflow
install.sh                  per-user install / uninstall
```

## Design notes and limits

- **Key-down only, one sound per press.** There are no separate key-release
  samples, no per-key sounds beyond the four categories, no mouse clicks, and
  no per-application profiles. Auto-repeat and key releases are ignored.
- **Pitch shifting is varispeed**, not time-preserving pitch shifting. A higher
  pitch is slightly shorter; for short clicks this is natural and avoids the
  artifacts and latency of a phase vocoder. At ±6 semitones the effect is
  intentionally dramatic.
- **Audio mixing samples are in S16 units** and are clamped to ±32767 after
  summing voices. The playback thread writes 512-frame (about 11.6 ms) stereo
  chunks with a 4096-byte (about 23 ms) target PulseAudio buffer and a 2048-byte
  (512-frame) prebuffer — one chunk — so each clip starts quickly and the stream
  reliably resumes after going idle. (A zero prebuffer causes PipeWire's
  PulseAudio server to silently swallow every clip after the first underrun.)
- **No release-triggered audio** means the engine never needs to remember which
  physical key was pressed, which keeps the listener stateless and private.
- **Icons** are deliberately monochrome and shared: `keytock-mono` (white
  keycap, dark equalizer bars, white waves on a neutral dark rounded-square
  tile) is used for the tray, desktop entry, window icon and window header.
  `keytock-mono-muted` is the paused tray variant with a white slash instead of
  waves. The icons are ordinary non-symbolic images, so Cinnamon shows the white
  glyph as drawn instead of recoloring it to the panel foreground. The installer
  removes legacy icon names from older versions so the menu and tray do not keep
  showing the old artwork.
