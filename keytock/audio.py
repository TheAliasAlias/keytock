"""Low-latency, polyphonic keyboard-sound playback.

Playback uses the PulseAudio simple API through ``ctypes`` (available on Linux
Mint through PipeWire's PulseAudio compatibility server).  Samples are decoded
once with GStreamer and kept in memory; a worker thread mixes overlapping
keystrokes with linear-interpolated varispeed pitch shifting and writes small
stereo chunks with a short output buffer for low latency.

No network access and no audio recording are involved.
"""

from __future__ import annotations

import array
import ctypes
import ctypes.util
import random
import sys
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

SAMPLE_RATE = 44100
CHANNELS = 2
CHUNK_FRAMES = 512
MAX_VOICES = 32

# PulseAudio simple-stream buffer tuning (bytes, 4 bytes per stereo frame).
# A non-zero prebuffer is required: with PipeWire's PulseAudio server, prebuf=0
# lets the first clip play but silently swallows every clip after the stream
# underruns.  PULSE_PREBUF fits inside one mixer chunk so even a very short
# custom sound still reaches the threshold and starts playing.
PULSE_MAXLENGTH = 16384
PULSE_TLENGTH = 4096
PULSE_PREBUF = 2048
PULSE_MINREQ = 1024
PULSE_FRAGSIZE = 4096


class AudioError(RuntimeError):
    """A sound could not be decoded, or the audio output could not be opened."""


def semitones_to_factor(semitones: float) -> float:
    """Convert a pitch offset in semitones to a playback-rate factor."""
    return 2.0 ** (float(semitones) / 12.0)


def combined_gain(master_percent: float, kind_percent: float) -> float:
    """Effective linear gain from two 0-100 volume controls."""
    master = max(0.0, min(100.0, float(master_percent))) / 100.0
    kind = max(0.0, min(100.0, float(kind_percent))) / 100.0
    return master * kind


def random_pitch_factor(pitch_range: float, rng: random.Random | None = None) -> float:
    """Pick a uniformly distributed pitch factor within +/- ``pitch_range`` semitones."""
    source = rng if rng is not None else random
    spread = max(0.0, float(pitch_range))
    if spread <= 0.0:
        return 1.0
    return semitones_to_factor(source.uniform(-spread, spread))


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------

_gst_lock = threading.Lock()
_gst_state: dict[str, object] = {"initialized": False, "error": None, "modules": None}


def _gstreamer():
    """Import and initialise GStreamer lazily. Returns (Gst, GstApp) or raises AudioError."""
    with _gst_lock:
        if _gst_state["initialized"]:
            if _gst_state["error"]:
                raise AudioError(str(_gst_state["error"]))
            return _gst_state["modules"]
        try:
            import gi

            gi.require_version("Gst", "1.0")
            gi.require_version("GstApp", "1.0")
            from gi.repository import Gst, GstApp

            Gst.init(None)
            _gst_state.update(initialized=True, error=None, modules=(Gst, GstApp))
            return Gst, GstApp
        except Exception as exc:  # pragma: no cover - depends on system packages
            message = f"GStreamer is not available for decoding ({exc})"
            _gst_state.update(initialized=True, error=message, modules=None)
            raise AudioError(message) from exc


def _decode_with_gstreamer(path: Path) -> array.array:
    Gst, GstApp = _gstreamer()
    uri = Gst.filename_to_uri(str(path.resolve()))
    description = (
        f'uridecodebin name=decoder uri="{uri}" ! audioconvert ! audioresample ! '
        f"audio/x-raw,format=S16LE,channels=1,rate={SAMPLE_RATE} ! "
        "appsink name=sink sync=false emit-signals=false"
    )
    try:
        pipeline = Gst.parse_launch(description)
    except Exception as exc:
        raise AudioError(f"Could not build the audio decoder ({exc})") from exc

    sink = pipeline.get_by_name("sink")
    samples = array.array("h")
    try:
        pipeline.set_state(Gst.State.PLAYING)
        while True:
            sample = sink.try_pull_sample(5 * Gst.SECOND)
            if sample is None:
                break
            buffer = sample.get_buffer()
            ok, info = buffer.map(Gst.MapFlags.READ)
            if not ok:
                continue
            try:
                if info.data:
                    samples.frombytes(info.data)
            finally:
                buffer.unmap(info)

        message = pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR)
        if message is not None:
            error, _debug = message.parse_error()
            raise AudioError(f"Could not decode audio: {error.message}")
    finally:
        pipeline.set_state(Gst.State.NULL)

    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def _decode_wav_fallback(path: Path) -> array.array:
    """Decode 16-bit PCM WAV when GStreamer is unavailable, resampling to 44.1 kHz."""
    try:
        with wave.open(str(path), "rb") as handle:
            if handle.getsampwidth() != 2:
                raise AudioError("Only 16-bit WAV files can be decoded without GStreamer")
            channels = handle.getnchannels()
            rate = handle.getframerate()
            raw = handle.readframes(handle.getnframes())
    except AudioError:
        raise
    except (OSError, wave.Error, EOFError) as exc:
        raise AudioError(f"Could not decode WAV file: {exc}") from exc

    data = array.array("h")
    data.frombytes(raw)
    if sys.byteorder == "big":
        data.byteswap()
    if channels > 1:
        mono = array.array("h")
        frames = len(data) // channels
        for index in range(frames):
            base = index * channels
            mono.append(int(sum(data[base:base + channels]) / channels))
        data = mono
    if rate != SAMPLE_RATE and len(data) > 1:
        ratio = rate / SAMPLE_RATE
        count = max(1, int(len(data) / ratio))
        resampled = array.array("h")
        for index in range(count):
            position = index * ratio
            left = int(position)
            frac = position - left
            right = min(left + 1, len(data) - 1)
            resampled.append(int(data[left] + (data[right] - data[left]) * frac))
        data = resampled
    return data


def decode_audio(path: Path | str) -> array.array:
    """Decode any GStreamer-supported audio file to mono signed 16-bit at 44.1 kHz."""
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise AudioError(f"Sound file not found: {file_path}")

    gst_error: AudioError | None = None
    try:
        samples = _decode_with_gstreamer(file_path)
    except AudioError as exc:
        gst_error = exc
        samples = None

    if samples is None:
        # Built-in files are plain 16-bit WAV, so WAV playback survives a missing
        # GStreamer install; other formats need GStreamer.
        if file_path.suffix.lower() == ".wav":
            try:
                samples = _decode_wav_fallback(file_path)
            except AudioError:
                raise gst_error or AudioError("Could not decode WAV file")
        else:
            raise gst_error or AudioError("Could not decode audio file")

    if len(samples) < 2:
        raise AudioError("The audio file is empty or too short")
    return samples


# ---------------------------------------------------------------------------
# Mixer
# ---------------------------------------------------------------------------

@dataclass(slots=True)
class Voice:
    samples: array.array
    gain: float
    step: float
    pos: float = 0.0


class Mixer:
    """Mixes active voices into interleaved stereo S16LE chunks.

    Linear interpolation with a step > 1 raises pitch and shortens the sound
    (varispeed), which is exactly how a physical click changes when played
    faster.  Not thread-safe by itself; AudioEngine guards it with a lock.
    """

    def __init__(self, max_voices: int = MAX_VOICES) -> None:
        self.max_voices = max(1, int(max_voices))
        self._voices: list[Voice] = []

    @property
    def voice_count(self) -> int:
        return len(self._voices)

    def has_voices(self) -> bool:
        return bool(self._voices)

    def add(self, samples: array.array, gain: float, pitch_factor: float) -> bool:
        if gain <= 0.0 or pitch_factor <= 0.0 or len(samples) < 2:
            return False
        if len(self._voices) >= self.max_voices:
            self._voices.pop(0)
        self._voices.append(Voice(samples=samples, gain=float(gain), step=float(pitch_factor)))
        return True

    def clear(self) -> None:
        self._voices.clear()

    def mix(self, frames: int = CHUNK_FRAMES) -> bytes | None:
        """Render the next chunk; returns ``None`` when there is nothing to play."""
        if not self._voices:
            return None
        frames = max(1, int(frames))
        accum = [0.0] * frames
        remaining: list[Voice] = []
        produced = False

        for voice in self._voices:
            data = voice.samples
            last = len(data) - 1
            pos = voice.pos
            step = voice.step
            gain = voice.gain
            index = 0
            while index < frames and pos < last:
                left = int(pos)
                frac = pos - left
                accum[index] += (data[left] + (data[left + 1] - data[left]) * frac) * gain
                pos += step
                index += 1
            voice.pos = pos
            if index > 0:
                produced = True
            if pos < last:
                remaining.append(voice)

        self._voices = remaining
        if not produced:
            return None

        # Voice samples are already in signed 16-bit units, so the mix is too.
        output = array.array("h")
        append = output.append
        for value in accum:
            if value > 32767.0:
                sample = 32767
            elif value < -32767.0:
                sample = -32767
            else:
                sample = int(value)
            append(sample)
            append(sample)
        if sys.byteorder == "big":
            output.byteswap()
        return output.tobytes()


# ---------------------------------------------------------------------------
# PulseAudio output
# ---------------------------------------------------------------------------

class Sink(Protocol):
    def open(self) -> None: ...
    def write(self, data: bytes) -> None: ...
    def close(self) -> None: ...


class _PaSampleSpec(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_int),
        ("rate", ctypes.c_uint32),
        ("channels", ctypes.c_uint8),
    ]


class _PaBufferAttr(ctypes.Structure):
    _fields_ = [
        ("maxlength", ctypes.c_uint32),
        ("tlength", ctypes.c_uint32),
        ("prebuf", ctypes.c_uint32),
        ("minreq", ctypes.c_uint32),
        ("fragsize", ctypes.c_uint32),
    ]


class PulseSink:
    """Thin wrapper around ``pa_simple_*`` from libpulse-simple."""

    PA_SAMPLE_S16LE = 3
    PA_STREAM_PLAYBACK = 1
    _lib = None
    _load_lock = threading.Lock()

    @classmethod
    def _library(cls):
        with cls._load_lock:
            if cls._lib is not None:
                return cls._lib
            names = [ctypes.util.find_library("pulse-simple"), "libpulse-simple.so.0"]
            library = None
            last_error: Exception | None = None
            for name in names:
                if not name:
                    continue
                try:
                    library = ctypes.CDLL(name)
                    break
                except OSError as exc:
                    last_error = exc
            if library is None:
                raise AudioError(f"PulseAudio client library not found ({last_error})")

            library.pa_simple_new.argtypes = [
                ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p,
                ctypes.c_char_p, ctypes.POINTER(_PaSampleSpec), ctypes.c_void_p,
                ctypes.POINTER(_PaBufferAttr), ctypes.POINTER(ctypes.c_int),
            ]
            library.pa_simple_new.restype = ctypes.c_void_p
            library.pa_simple_write.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_int),
            ]
            library.pa_simple_write.restype = ctypes.c_int
            library.pa_simple_free.argtypes = [ctypes.c_void_p]
            library.pa_simple_free.restype = None
            library.pa_strerror.argtypes = [ctypes.c_int]
            library.pa_strerror.restype = ctypes.c_char_p
            cls._lib = library
            return library

    def __init__(self) -> None:
        self._handle: int | None = None
        self._lib = None

    def open(self) -> None:
        library = self._library()
        spec = _PaSampleSpec(self.PA_SAMPLE_S16LE, SAMPLE_RATE, CHANNELS)
        # 4096 bytes = 1024 stereo frames = ~23 ms target buffer, with a
        # 2048-byte prebuffer (~11.6 ms) that makes the stream resume reliably
        # after going idle. See the PULSE_* constants above for details.
        attributes = _PaBufferAttr(
            PULSE_MAXLENGTH, PULSE_TLENGTH, PULSE_PREBUF, PULSE_MINREQ, PULSE_FRAGSIZE
        )
        error = ctypes.c_int(0)
        handle = library.pa_simple_new(
            None,
            b"KeyTock",
            self.PA_STREAM_PLAYBACK,
            None,
            b"Keyboard sounds",
            ctypes.byref(spec),
            None,
            ctypes.byref(attributes),
            ctypes.byref(error),
        )
        if not handle:
            detail = library.pa_strerror(error.value)
            message = detail.decode("utf-8", "replace") if detail else f"error {error.value}"
            raise AudioError(f"Audio output is unavailable: {message}")
        self._lib = library
        self._handle = handle

    def write(self, data: bytes) -> None:
        if not self._handle or self._lib is None:
            raise AudioError("Audio output is not open")
        error = ctypes.c_int(0)
        if self._lib.pa_simple_write(self._handle, data, len(data), ctypes.byref(error)) < 0:
            detail = self._lib.pa_strerror(error.value)
            message = detail.decode("utf-8", "replace") if detail else f"error {error.value}"
            raise AudioError(f"Audio output failed: {message}")

    def close(self) -> None:
        if self._handle and self._lib is not None:
            try:
                self._lib.pa_simple_free(self._handle)
            finally:
                self._handle = None
                self._lib = None


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class AudioEngine:
    """Owns the sound cache, the mixer and the playback worker thread."""

    def __init__(self, sink_factory: Callable[[], Sink] = PulseSink,
                 chunk_frames: int = CHUNK_FRAMES,
                 max_voices: int = MAX_VOICES) -> None:
        self._sink_factory = sink_factory
        self._chunk_frames = chunk_frames
        self._cond = threading.Condition()
        self._mixer = Mixer(max_voices=max_voices)
        self._thread: threading.Thread | None = None
        self._stop = False
        self._shutdown = False
        self._cache: dict[tuple[str, int, int], array.array] = {}
        self._cache_lock = threading.Lock()
        self._error_lock = threading.Lock()
        self._last_error: str | None = None

    # -- sound cache --------------------------------------------------------

    def load(self, path: Path | str) -> array.array:
        """Decode ``path`` (or return the cached samples). May raise AudioError."""
        file_path = Path(path).expanduser()
        try:
            stat = file_path.stat()
        except OSError as exc:
            raise AudioError(f"Sound file not found: {file_path}") from exc
        resolved = str(file_path.resolve())
        key = (resolved, stat.st_mtime_ns, stat.st_size)
        with self._cache_lock:
            cached = self._cache.get(key)
        if cached is not None:
            return cached

        samples = decode_audio(file_path)
        with self._cache_lock:
            for old_key in [k for k in self._cache if k[0] == resolved]:
                self._cache.pop(old_key, None)
            self._cache[key] = samples
        return samples

    # -- playback -----------------------------------------------------------

    def submit(self, samples: array.array, gain: float = 1.0,
               pitch_factor: float = 1.0) -> bool:
        """Queue already-decoded samples; safe to call from any thread."""
        with self._cond:
            if self._shutdown:
                return False
            if not self._mixer.add(samples, gain, pitch_factor):
                return False
            if self._thread is None or not self._thread.is_alive():
                self._stop = False
                self._thread = threading.Thread(
                    target=self._run, name="keytock-audio", daemon=True
                )
                self._thread.start()
            self._cond.notify()
            return True

    def play(self, path: Path | str, gain: float = 1.0,
             pitch_factor: float = 1.0) -> bool:
        """Decode if needed, then queue a sound. Returns False on failure."""
        if gain <= 0.0 or pitch_factor <= 0.0:
            return False
        try:
            samples = self.load(path)
        except AudioError as exc:
            self._set_error(str(exc))
            return False
        return self.submit(samples, gain, pitch_factor)

    def clear(self) -> None:
        with self._cond:
            self._mixer.clear()
            self._cond.notify_all()

    @property
    def busy(self) -> bool:
        with self._cond:
            return self._mixer.has_voices()

    @property
    def last_error(self) -> str | None:
        with self._error_lock:
            return self._last_error

    def _set_error(self, message: str | None) -> None:
        with self._error_lock:
            self._last_error = message

    def stop(self, timeout: float = 2.0) -> None:
        with self._cond:
            self._shutdown = True
            self._stop = True
            self._mixer.clear()
            self._cond.notify_all()
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _run(self) -> None:
        sink: Sink | None = None
        try:
            while True:
                with self._cond:
                    while not self._stop and not self._mixer.has_voices():
                        self._cond.wait(timeout=1.0)
                    if self._stop:
                        break
                    data = self._mixer.mix(self._chunk_frames)
                if data is None:
                    continue
                try:
                    if sink is None:
                        candidate = self._sink_factory()
                        candidate.open()
                        sink = candidate
                        self._set_error(None)
                    sink.write(data)
                except Exception as exc:
                    self._set_error(str(exc) or exc.__class__.__name__)
                    if sink is not None:
                        try:
                            sink.close()
                        except Exception:
                            pass
                        sink = None
                    with self._cond:
                        self._mixer.clear()
                        if not self._stop:
                            self._cond.wait(timeout=0.25)
        finally:
            if sink is not None:
                try:
                    sink.close()
                except Exception:
                    pass
