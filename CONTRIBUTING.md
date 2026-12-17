# Contributing to KeyTock

Thanks for helping improve KeyTock. Bug reports, sound-pack ideas, UI polish
and code contributions are all welcome.

## Reporting a problem

Please include:

- Linux Mint / Cinnamon version and whether the session is **Wayland** or **X11**
  (`echo $XDG_SESSION_TYPE`)
- KeyTock version (`./bin/keytock --version` or `~/.local/bin/keytock --version`)
- What you did, what you expected, and what happened
- Output from running KeyTock in a terminal with debug logging:

  ```bash
  ./bin/keytock --debug
  ```

  Debug logs contain backend lifecycle events and device names, never typed
  keys. Please still skim logs before posting.
- For input problems: whether the banner is green, amber or red, and the output
  of `id -nG` (confirming `input` membership on Wayland). Do not post passwords
  or full environment dumps.

Useful backend isolation checks:

```bash
KEYTOCK_BACKEND=x11 ./bin/keytock    # X RECORD fallback (X11 sessions or XWayland)
KEYTOCK_BACKEND=evdev ./bin/keytock  # force /dev/input on Wayland
KEYTOCK_BACKEND=none ./bin/keytock   # disable capture while checking the UI/audio
```

If **Test** buttons work repeatedly but physical keys do not, the problem is in
the input path; if Test itself is silent, it is in audio/decoding. That split
makes bug reports much easier to triage.

## Development setup

Everything runs from a checkout with Linux Mint's system Python and GI stack; no
virtualenv or pip install is needed. On Debian/Ubuntu/Mint:

```bash
sudo apt install \
  python3-gi python3-gi-cairo gir1.2-gtk-3.0 \
  gir1.2-ayatanaappindicator3-0.1 python3-xlib \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  libpulse0
```

Run the app straight from the checkout:

```bash
./bin/keytock
./bin/keytock --debug
```

Install or remove the per-user copy (launcher, menu entry, icons):

```bash
./install.sh
./install.sh --uninstall
```

Re-run `./install.sh` after editing the checkout to update the installed copy.
Test the installer in a throwaway home before shipping installer changes:

```bash
H=$(mktemp -d)
HOME="$H" XDG_CONFIG_HOME="$H/.config" XDG_SESSION_TYPE=x11 ./install.sh
HOME="$H" XDG_CONFIG_HOME="$H/.config" ./install.sh --uninstall
rm -rf "$H"
```

## Tests and CI

```bash
python3 -m unittest discover -s tests -v
```

The unit suite has no display, audio-server or input-device requirements. CI
(`.github/workflows/tests.yml`) runs the same command on Ubuntu 24.04 for every
push and pull request. Please add or update tests for behavior changes,
especially anything touching config validation, mixing math, key classification,
backend event parsing, or the `PULSE_*` buffer constants.

Some things need manual verification because the unit suite cannot see them:

- Layout: all sliders should stay the same length and columns should align (see
  the constants and notes in `docs/architecture.md`).
- Tray: **Open KeyTock**, **Sounds enabled** (icon changes active/paused) and
  **Quit KeyTock** (process exits, tray item disappears).
- Audio: sequential clip playback after an idle period, not just the first clip
  (the zero-prebuffer PipeWire bug described in `docs/architecture.md`).

## Regenerating bundled assets

```bash
python3 tools/generate_sounds.py   # 12 WAVs: mechanical/typewriter/soft × 4 categories
python3 tools/make_icons.py        # PNG sizes for active and muted icons
```

Both generators are deterministic. Keep the generated files in the commit so
checkouts work without regeneration. If you change sound synthesis, mention the
audible difference in the pull request; if you add a preset, add it to
`PRESET_LABELS` in `keytock/config.py`, generate its sounds, and update the
README/architecture docs.

## Code guidelines

- Use the existing structure and style; standard library + PyGObject/GStreamer
  only, no pip dependencies.
- Keep the input hot path free of GTK calls, file I/O and decoding. Call
  `AudioEngine.submit` with already-decoded samples from the immutable playback
  parameters.
- Never log, persist or transmit key codes, keysyms or typed text. Logging the
  four-way category at debug level is also discouraged; debug logs are for
  device/backend lifecycle and errors.
- Preserve the privacy/security properties: devices are opened read-only and
  never grabbed; the app makes no network connections at runtime.
- Validate any new setting in `Settings.from_dict` and update round-trip tests.
- Keep sound references either `builtin:<preset>/<kind>` or absolute paths.
- Keep user-facing text in `app.py` concise and the layout tidy; the window uses
  fixed geometry constants so rows stay aligned.

## Pull requests

1. Fork the repository and create a topic branch.
2. Make focused changes with tests and documentation updates.
3. Run `python3 -m unittest discover -s tests -v` and the relevant manual checks
   above.
4. Describe what changed, how it was tested, and any UI/sound impact in the PR.

By contributing, you agree that your contributions are licensed under the
project's [MIT License](LICENSE).
