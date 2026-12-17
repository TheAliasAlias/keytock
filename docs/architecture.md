# Architecture

KeyTock is a small, dependency-light GTK3 application. This document explains
how the pieces fit together, which threads exist, and why the input and audio
paths are built the way they are.

## At a glance

```
 physical keyboard
        │
        ▼
 ┌──────────────────────┐   Wayland: /dev/input/event*  (evdev, input group)
 │ Input backend thread │   X11:     X RECORD extension (python3-xlib)
 └──────────┬───────────┘
            │ key kind only: normal | enter | space | escape
            ▼
 ┌──────────────────────┐
 │ Controller._on_key   │   reads immutable playback params + decoded samples
 └──────────┬───────────┘
            │ submit(samples, gain, random pitch factor)
            ▼
 ┌──────────────────────┐   worker thread + Mixer (up to 32 voices)
 │ AudioEngine          │   varispeed resampling, S16 stereo mix
 └──────────┬───────────┘
            ▼
 ┌──────────────────────┐   libpulse-simple via ctypes (PipeWire-Pulse/PulseAudio)
 │ PulseSink            │   512-frame chunks, 2048-byte prebuffer
 └──────────────────────┘
            │
            ▼
       speakers / headphones
```

In parallel, the GTK main thread owns the settings window, tray menu, banners,
auto-save timer and audio-error polling. Input and audio threads never touch GTK
widgets.

## Modules

| File | Responsibility |
| --- | --- |
| `bin/keytock` | Resolves the checkout/install root, adds it to `sys.path`, calls `keytock.app.main`. |
| `keytock/app.py` | `KeyTockApplication` (single-instance `Gtk.Application`), `KeyTockController` (window, tray, banner, callbacks, settings wiring, shutdown), CLI argument parsing. |
| `keytock/keys.py` | The four sound categories, evdev key-code classification, X11 keysym classification and UI labels/glyphs. |
| `keytock/backends.py` | `EvdevBackend` (Wayland), `X11Backend` (X RECORD), sysfs keyboard discovery, `input_event` parsing, `BackendStatus`. |
| `keytock/audio.py` | GStreamer decoding, `Mixer`, `PulseSink`, `AudioEngine` worker/cache and the `PULSE_*` buffer tuning constants. |
| `keytock/config.py` | `Settings` dataclass, validation/clamping, atomic `ConfigStore`, built-in sound references and resolution. |
| `keytock/autostart.py` | XDG autostart desktop entry creation/removal and `Exec` quoting. |
| `keytock/resources.py` | App identity (`io.github.keytock.KeyTock`), version, asset/sound paths. |
| `tools/generate_sounds.py` | Deterministic synthesis of the 12 built-in WAV sounds. |
| `tools/make_icons.py` | Rasterizes the monochrome SVG icons (active and paused) into PNG sizes. |
| `data/io.github.keytock.KeyTock.desktop.in` | Desktop-entry template used by `install.sh`. |

## Threads and ownership

| Thread | Created by | Work | Blocking points |
| --- | --- | --- | --- |
| GTK main thread | `Gtk.Application` | Widgets, tray callbacks, config saves, banners, `_preview`, `engine.submit` for Test buttons, shutdown. | GLib main loop. |
| `keytock-evdev` | `EvdevBackend.start` (Wayland or `KEYTOCK_BACKEND=evdev`) | Scan sysfs every second, select on readable keyboard fds, unpack `input_event`, call `_on_key`. | `selector.select(timeout≤0.25s)`. |
| `keytock-x11` | `X11Backend.start` (X11 or `KEYTOCK_BACKEND=x11`) | Block inside `record.enable_context`; parse X events in the RECORD callback, call `_on_key`. | X11 socket. |
| `keytock-audio` | `AudioEngine.submit` on first voice | Wait on a `Condition`, mix chunks, open the sink if needed, write to `PulseSink`. | Condition wait or blocking `pa_simple_write`. |

Shared state is intentionally minimal:

- `KeyTockController._playback` is an immutable `PlaybackParams` dataclass
  (`enabled`, `master`, `volumes`, `pitch_range`) replaced atomically on the
  main thread. `_on_key` reads one local reference.
- `KeyTockController._samples` is a dict of immutable `array('h')` buffers,
  rebuilt and replaced copy-on-write whenever a sound changes. `_on_key` never
  decodes or touches files.
- `AudioEngine` guards the mixer/worker state with one `Condition`; its sample
  cache and `last_error` have separate locks.
- Backend status and audio errors reach the UI through `GLib.idle_add` (status)
  or a 700 ms main-loop poll (`last_error`). Audio success needs no UI update.

Keeping decoding and file access on the main thread means the input thread's
hot path is just a dictionary lookup, two multiplications and a condition
notification. That is what keeps key-to-sound latency low on Wayland.

## Input path

### Classification

Only key-down events matter (`EV_KEY`, value `1`). Releases (`0`) and
auto-repeat (`2`) are ignored, so holding a key gives one click. Mouse buttons
live at evdev code `0x100` and above and are ignored; normal keyboard keys are
codes `1..255`. Escape, Enter/Numpad Enter and Space map to their own categories;
everything else is `normal`. The X11 backend maps keycodes to keysyms with the
display keymap and checks `XK_Escape`, `XK_Return`, `XK_KP_Enter` and `XK_space`.

The full key code or keysym is used only for that comparison and is never
logged, stored, queued or sent anywhere. The callback receives a four-value
category string.

### Wayland: evdev

Wayland deliberately has no cross-client key-logging API. Like other Linux
key-sound apps, KeyTock reads kernel input devices directly:

1. `discover_keyboards` scans `/sys/class/input/event*/device/capabilities`.
   A device qualifies only when `EV_KEY` is advertised along with both `KEY_A`
   and `KEY_SPACE`. This excludes power/lid/video buttons, mice and touchpads.
2. Matching `/dev/input/eventN` nodes are opened with
   `O_RDONLY | O_NONBLOCK`. The backend never calls `EVIOCGRAB` and never writes
   to a device, so typing and shortcuts are unaffected.
3. A selector waits for readiness. Reads are drained into a small per-device
   buffer and unpacked as native `struct input_event` records (`llHHi`, 24 bytes
   on 64-bit Linux), tolerating partial records across reads.
4. The scan repeats every second, so hot-plugged keyboards are picked up. If no
   device can be opened but keyboards exist, the status becomes
   `permission_denied` and the UI shows the `usermod -aG input` instructions.

This is why Wayland requires the one-time `input` group setup. The trade-off is
documented in the README: group membership lets any process run by that user
read input devices, not just KeyTock.

### X11: X RECORD

On X11 sessions (or `KEYTOCK_BACKEND=x11`), `X11Backend` opens two Xlib display
connections, creates a RECORD context for core `KeyPress`/`KeyRelease` events
from all clients, and blocks in `enable_context`. A separate connection disables
the context on shutdown. X RECORD needs no extra group and captures keys typed
anywhere in the X session, including XWayland clients; it does not see keys
delivered only to native Wayland clients, which is why the controller selects
evdev on Wayland even when `DISPLAY` is set.

### Backend selection

| Condition | Backend |
| --- | --- |
| `KEYTOCK_BACKEND=none` | none (capture disabled) |
| `KEYTOCK_BACKEND=x11` | X RECORD |
| `KEYTOCK_BACKEND=evdev` | evdev |
| otherwise, `XDG_SESSION_TYPE=wayland` | evdev |
| otherwise, non-Wayland and `DISPLAY` set | X RECORD |
| otherwise | evdev |

## Audio path

### Decoding and caching

`AudioEngine.load` decodes a file once and caches the resulting mono
`array('h')` at 44.1 kHz, keyed by resolved path, mtime and size. Decoding uses
a GStreamer `uridecodebin → audioconvert → audioresample → appsink` pipeline
pulling S16LE samples from a worker-callable loop. If GStreamer is unavailable,
a pure-Python fallback handles 16-bit PCM WAV (including downmix and linear
resampling), which keeps the built-in sounds usable.

Custom files are validated through the same loader when selected, so an
unreadable or unsupported file is rejected in the UI instead of failing later.
Missing custom files at startup fall back to the Mechanical sound for that
category and are labelled `(missing)` on the row.

### Mixer

The mixer is a list of `Voice(samples, gain, step, pos)`. `step` is the pitch
factor `2^(semitones/12)`; output position advances by `step` and reads samples
with linear interpolation. A step above 1 plays faster and higher (shorter
duration); below 1 plays slower and lower. This varispeed approach avoids
time-stretching artifacts and extra latency on short clicks.

Each `mix(frames)` call adds all active voices into a float accumulator in
signed-16-bit units, clamps each sample to ±32767, duplicates the mono result to
both channels and returns interleaved S16LE bytes. Voices that reach the end of
their buffer are dropped. At most 32 voices exist; adding a 33rd drops the oldest.

`gain` is `master_volume/100 × category_volume/100`. Because the clamp happens
after summing voices, stacked loud sounds can clip rather than wrap, which is
preferable for short transients.

### Output: PulseAudio simple API and the prebuffer

`PulseSink` loads `libpulse-simple.so.0` with `ctypes` and uses
`pa_simple_new`/`pa_simple_write`/`pa_simple_free` with S16LE stereo at 44.1 kHz.
On Cinnamon this talks to PipeWire's PulseAudio compatibility server, or to
PulseAudio if present.

Buffer attributes matter for reliability:

| Constant | Bytes | Meaning |
| --- | ---: | --- |
| `PULSE_MAXLENGTH` | 16384 | Maximum buffer size. |
| `PULSE_TLENGTH` | 4096 | Target buffer (1024 stereo frames ≈ 23 ms). |
| `PULSE_PREBUF` | 2048 | Start threshold (512 frames ≈ 11.6 ms). |
| `PULSE_MINREQ` | 1024 | Minimum request size. |
| `PULSE_FRAGSIZE` | 4096 | Fragment size for recording (unused here). |

**Do not set `prebuf` to zero.** With PipeWire's PulseAudio server, a simple
stream opened with `prebuf=0` plays its first clip, then after the stream
underruns every later `pa_simple_write` succeeds without error while producing
no audio. That presents as "Test works once, then everything is silent." A
non-zero prebuffer makes the server wait for the threshold after an underrun and
resume normally. `PULSE_PREBUF` is deliberately no larger than one mixer chunk
(512 frames × 4 bytes = 2048 bytes) so even a 3 ms custom click fills the
threshold and starts playing. `tests/test_audio.py` guards these constraints.

The playback worker opens the sink lazily on the first voice, keeps it open
while idle, sets `last_error` and closes the sink if opening or writing fails,
clears queued voices, and retries on a later sound. `pa_simple_write` provides
flow control by blocking when the small buffer is full.

### Test previews versus typing

- Typing goes through `EvdevBackend`/`X11Backend` → `_on_key` → `engine.submit`
  using the immutable playback parameters and pre-decoded samples. It respects
  the enabled switch and volumes.
- The **Test** buttons call `_preview`, which uses the same engine and current
  volumes/pitch range but ignores the global pause switch, so a row can always
  be auditioned. Pausing sounds does not prevent previews.

## Settings and autostart

`ConfigStore` reads `~/.config/keytock/settings.json` (or `$XDG_CONFIG_HOME`).
`Settings.from_dict` treats the file as untrusted input and falls back per field:
volumes are clamped to 0–100, pitch to 0–6.0 (rounded to one decimal), booleans
must actually be booleans, built-in sound references must name a known preset
and match their category, and unknown values fall back to defaults. Saves write
a temporary file next to the target and `os.replace` it, so a crash cannot leave
a half-written config.

`custom_sounds` is a most-recently-used list of up to
`MAX_SAVED_CUSTOM_SOUNDS = 12` custom audio paths, shared by all four sound
menus. On load, non-strings, blanks, built-in references and duplicate paths are
dropped (comparison uses `custom_path_key`, which expands `~` and normalizes the
path). Any custom path currently selected in `sounds` is merged into the list
even if it was missing from the saved list, so older settings files and
hand-edited configs never lose access to the current custom sound. Choosing a
custom file (or selecting one from a row's menu) calls
`Settings.remember_custom_sound`, which moves it to the front and trims the
tail. Selecting a built-in sound leaves the remembered list untouched, which is
what makes switching back and forth between custom setups and built-ins cheap.

A row's sound menu is built on each click: the three built-ins, then a disabled
"Saved custom sounds" heading with the remembered files (checkmark on the
current selection, parent-folder suffix when two files share a basename,
`(missing)` suffix when the file is absent), then **Choose audio file…**.
Selecting a missing entry shows an error dialog and does not change the current
sound; missing files are never decoded in the menu-building path.

The UI marks settings dirty and flushes via a 200 ms debounce; quitting flushes
synchronously. `autostart.py` writes an XDG desktop entry with the installed
launcher (or, from a checkout, the current Python interpreter plus
`bin/keytock`) and `--minimized`. On start, the presence of that autostart file
is treated as the source of truth for the checkbox, so external edits are
reflected.

## UI and tray

`KeyTockController` builds a single window with:

- hero header and master **Sounds on** switch
- one dynamic status/error banner (priority: audio error → permission denied /
  unavailable → paused → listening → starting)
- four sound rows with keycap, title/subtitle, per-category volume slider and
  percentage, sound chooser button + menu, and **Test**
- Output & feel card with master volume and random pitch range
- footer with **Start at login**, privacy note and **Quit**

Layout geometry is fixed through shared constants (`SLIDER_WIDTH = 280`,
`SOUND_BUTTON_WIDTH = 200`, `TEST_BUTTON_WIDTH = 80`, `ROW_HEIGHT = 60`).
Explicit `hexpand=False` on sound-box containers prevents an expanding label
inside the sound button from bubbling computed expansion into the row and
stealing width from the slider column. That is what keeps all six sliders
identical in length and all row controls aligned. Output columns use a
homogeneous two-column card with centered blocks so both sliders and value
labels line up symmetrically.

The tray indicator is loaded from Ayatana AppIndicator 3 (with an
AppIndicator3 fallback). Its menu is:

1. **Open KeyTock** — shows/raises the window and withdraws the hidden
   notification.
2. **Sounds enabled** — check item wired to the same `_set_enabled` path as the
   header switch.
3. **Quit KeyTock** — invokes `_quit`, which stops the backend, flushes settings,
   stops the audio worker and quits the application.

All app surfaces share one monochrome icon family rather than using a colored
logo or the old black-on-transparent symbolic glyphs:

- `assets/keytock-mono.svg` / `.png` — a white keycap with dark equalizer bars
  and white sound waves on a neutral dark rounded-square tile.
- `assets/keytock-mono-muted.svg` / `.png` — the same tile with a white slash
  instead of waves, used only for the paused tray state.

The active icon is used for the tray (`keytock-mono`), desktop entry
(`Icon=keytock-mono` in the installer template and autostart file), window icon
(`ICON_128`), window hero header (`ICON_64`) and notifications. The muted icon
is what the tray switches to when sounds are disabled.

The tray indicator is given the icon-theme names `keytock-mono` and
`keytock-mono-muted` after `install.sh`; when run from a checkout without those
icons installed, it gets absolute paths to `assets/keytock-mono-64.png` and
`assets/keytock-mono-muted-64.png`. The names deliberately avoid `symbolic`:
Cinnamon treats anything matching `symbolic` as a symbolic icon and recolors
its alpha mask to the panel foreground. A black symbolic glyph therefore became
invisible black-on-black on a dark panel. Non-symbolic icons are loaded as
full-colour textures, so the dark tile stays dark and the white glyph stays
white regardless of panel color.

Verified through the exported StatusNotifierItem properties: `IconName` switches
between `keytock-mono` and `keytock-mono-muted`, and the title becomes
"KeyTock — paused". `install.sh` removes legacy icon names (`keytock`,
`keytock-muted`, `keytock-symbolic`, `keytock-muted-symbolic`) before copying
the new icons so cached menu/tray artwork from older versions is replaced.

Closing the window hides it and sends a one-time desktop notification; if
AppIndicator is unavailable, closing quits instead of trapping a hidden
process.

## Shutdown sequence

`_quit` is idempotent and guards later callbacks with `_quitting`:

1. Stop the polling timeout source if present.
2. `backend.stop()` — sets the stop event, joins the evdev thread (selector
   times out within 250 ms) or disables the X RECORD context and joins the X11
   thread.
3. Cancel any debounce timer and save settings synchronously.
4. `engine.stop()` — marks shutdown, clears voices, wakes and joins the audio
   worker, which closes the sink on the way out.
5. Mark the tray indicator passive, then `Gtk.Application.quit()`. `do_shutdown`
   calls `shutdown()` again, which is a no-op.

## Testing strategy

The unit suite uses stdlib `unittest` and avoids real audio devices or displays:

- Pure logic: key classification, config parsing/clamping, sound-ref resolution,
  `Exec` quoting, mix math, pitch/volume calculations, mode decisions.
- Device-independent backend tests: sysfs capability fixtures, `input_event`
  parsing, and a FIFO-backed fake `/dev/input/event0` driven by a writer thread
  to exercise discovery, status, selector wakeups and classification end to end.
- Audio tests: GStreamer decode of all bundled sounds, invalid-file errors, WAV
  fallback, a fake sink for playback/failure recovery, and buffer-constant
  regression guards.
- Asset checks: all 12 WAVs have valid format, duration, peak/RMS and activity;
  all monochrome active/paused icons exist; and custom-sound memory
  validation, MRU ordering, deduplication, capping and legacy-config merging.

Manual/integration verification performed during development went further:
live X RECORD capture with XTest-injected keys into PipeWire output, real
DBusMenu clicks on the tray menu to toggle sounds and quit, in-process GUI
callback checks, and PipeWire monitor-source recordings to confirm that multiple
sequential and threaded clips (including after idle gaps longer than seven
seconds) are actually audible. CI runs the unit suite only, because it has no
audio server, display or input permissions.

## Privacy and security notes

- Input callbacks receive only a category string; no typed text or raw key code
  is logged or persisted. `--debug` logs device names and backend lifecycle
  events, not keys.
- No network code exists at runtime.
- Reading `/dev/input` on Wayland requires `input` group membership. This is a
  real trade-off, not just a checkbox: any process run by that user can read the
  devices. The app opens them read-only, never grabs them, and uses category-only
  processing; users who do not want that group membership can use an X11 session
  (X RECORD needs no group).
- Custom sound files are decoded by GStreamer and stored as absolute paths in
  settings; no shell is invoked with user-provided paths.
- `install.sh` runs as the normal user and only writes inside `$KEYTOCK_PREFIX`
  plus its own icon, launcher, menu and autostart paths. Uninstalling keeps
  settings, and an unrelated existing launcher is backed up before linking the
  new one.
