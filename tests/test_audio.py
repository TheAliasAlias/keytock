import array
import math
import random
import struct
import tempfile
import time
import unittest
import wave
from pathlib import Path

from keytock.audio import (
    AudioEngine,
    AudioError,
    CHANNELS,
    CHUNK_FRAMES,
    Mixer,
    PULSE_MAXLENGTH,
    PULSE_MINREQ,
    PULSE_PREBUF,
    PULSE_TLENGTH,
    SAMPLE_RATE,
    _decode_wav_fallback,
    combined_gain,
    decode_audio,
    random_pitch_factor,
    semitones_to_factor,
)
from keytock.resources import SOUNDS_DIR


def samples_from(values):
    return array.array("h", values)


def left_channel(data: bytes) -> list[int]:
    count = len(data) // 4
    return [struct.unpack_from("<hh", data, i * 4)[0] for i in range(count)]


def wait_until(predicate, timeout=3.0, interval=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


class MathTests(unittest.TestCase):
    def test_semitones_to_factor(self):
        self.assertAlmostEqual(semitones_to_factor(0), 1.0)
        self.assertAlmostEqual(semitones_to_factor(12), 2.0)
        self.assertAlmostEqual(semitones_to_factor(-12), 0.5)
        self.assertAlmostEqual(semitones_to_factor(6), math.sqrt(2.0))

    def test_pulse_buffer_keeps_nonzero_prebuffer(self):
        # Regression guard for PipeWire's PulseAudio server: prebuf=0 plays the
        # first clip and then silently drops every clip after the stream is idle.
        chunk_bytes = CHUNK_FRAMES * CHANNELS * 2
        self.assertGreater(PULSE_PREBUF, 0)
        self.assertGreaterEqual(PULSE_PREBUF, PULSE_MINREQ)
        self.assertLessEqual(PULSE_PREBUF, chunk_bytes)  # one chunk must fill it
        self.assertGreaterEqual(PULSE_TLENGTH, PULSE_PREBUF)
        self.assertLessEqual(PULSE_TLENGTH, PULSE_MAXLENGTH)

    def test_combined_gain(self):
        self.assertAlmostEqual(combined_gain(80, 50), 0.4)
        self.assertEqual(combined_gain(0, 100), 0.0)
        self.assertEqual(combined_gain(-10, 150), 0.0)  # master clamped to zero
        self.assertEqual(combined_gain(100, 150), 1.0)
        self.assertEqual(combined_gain(150, 100), 1.0)

    def test_random_pitch_range(self):
        self.assertEqual(random_pitch_factor(0.0), 1.0)
        rng = random.Random(7)
        factors = [random_pitch_factor(2.0, rng) for _ in range(300)]
        low, high = semitones_to_factor(-2.0), semitones_to_factor(2.0)
        self.assertTrue(all(low <= f <= high for f in factors))
        self.assertGreater(max(factors), 1.1)
        self.assertLess(min(factors), 0.9)
        self.assertEqual(random_pitch_factor(-3.0, rng), 1.0)


class MixerTests(unittest.TestCase):
    def test_basic_mix_gain_and_stereo(self):
        mixer = Mixer()
        data = samples_from([0, 1000, 2000, 3000, 4000, 5000])
        self.assertTrue(mixer.add(data, gain=0.5, pitch_factor=1.0))
        self.assertEqual(mixer.voice_count, 1)
        chunk = mixer.mix(4)
        self.assertEqual(len(chunk), 4 * 4)
        self.assertEqual(left_channel(chunk), [0, 500, 1000, 1500])
        stereo = struct.unpack("<8h", chunk)
        self.assertEqual(stereo[0::2], stereo[1::2])  # left == right
        self.assertEqual(mixer.voice_count, 1)  # one more output frame remains

        tail = mixer.mix(4)
        self.assertEqual(left_channel(tail), [2000, 0, 0, 0])
        self.assertEqual(mixer.voice_count, 0)
        self.assertIsNone(mixer.mix(4))

    def test_pitch_factor_speeds_up_sound(self):
        mixer = Mixer()
        data = samples_from([i * 100 for i in range(40)])
        mixer.add(data, 1.0, 2.0)
        chunk = mixer.mix(10)
        # step 2.0 reads frames 0, 2, 4, ... -> values 0, 200, 400, ...
        self.assertEqual(left_channel(chunk), [0, 200, 400, 600, 800, 1000, 1200, 1400, 1600, 1800])
        # 20 output frames cover the 40-frame sound.
        chunks = [chunk]
        while mixer.voice_count:
            chunks.append(mixer.mix(10))
        output = left_channel(b"".join(chunks))
        self.assertEqual(len(output), 20)
        self.assertEqual(output[-1], 3800)

    def test_pitch_factor_slows_down_sound(self):
        mixer = Mixer()
        data = samples_from([0, 1000, 2000, 3000])
        mixer.add(data, 1.0, 0.5)
        chunk = mixer.mix(5)
        self.assertEqual(left_channel(chunk), [0, 500, 1000, 1500, 2000])
        self.assertEqual(mixer.voice_count, 1)
        tail = left_channel(mixer.mix(2))
        self.assertEqual(tail[0], 2500)
        self.assertEqual(mixer.voice_count, 0)  # the fourth input frame is the endpoint

    def test_invalid_voice_parameters(self):
        mixer = Mixer()
        data = samples_from([100, 200, 300])
        self.assertFalse(mixer.add(data, 0.0, 1.0))
        self.assertFalse(mixer.add(data, 1.0, 0.0))
        self.assertFalse(mixer.add(samples_from([100]), 1.0, 1.0))
        self.assertFalse(mixer.add(samples_from([]), 1.0, 1.0))
        self.assertIsNone(mixer.mix(4))
        self.assertEqual(mixer.voice_count, 0)

    def test_clipping(self):
        mixer = Mixer()
        loud = samples_from([32767, 32767, 32767])
        mixer.add(loud, 1.0, 1.0)
        mixer.add(loud, 1.0, 1.0)
        self.assertEqual(left_channel(mixer.mix(2))[:2], [32767, 32767])
        mixer.add(samples_from([-32768, -32768, -32768]), 1.0, 1.0)
        mixer.add(samples_from([-32768, -32768, -32768]), 1.0, 1.0)
        self.assertEqual(left_channel(mixer.mix(2))[:2], [-32767, -32767])

    def test_polyphony_and_voice_limit(self):
        mixer = Mixer(max_voices=2)
        one = samples_from([10000] * 8)
        two = samples_from([20000] * 8)
        three = samples_from([30000] * 8)
        mixer.add(one, 0.1, 1.0)    # 1000
        mixer.add(two, 0.2, 1.0)    # 4000
        self.assertEqual(left_channel(mixer.mix(2))[:2], [5000, 5000])
        mixer.add(three, 0.1, 1.0)  # 3000; oldest voice (one) is dropped
        self.assertEqual(mixer.voice_count, 2)
        self.assertEqual(left_channel(mixer.mix(2))[:2], [7000, 7000])


class DecodeTests(unittest.TestCase):
    def test_decode_every_builtin_sound(self):
        for preset in ("mechanical", "typewriter", "soft"):
            for kind in ("normal", "space", "enter", "escape"):
                samples = decode_audio(SOUNDS_DIR / preset / f"{kind}.wav")
                self.assertGreater(len(samples), SAMPLE_RATE // 25)
                self.assertLess(len(samples), SAMPLE_RATE)
                self.assertGreater(max(abs(v) for v in samples), 1000)

    def test_missing_and_garbage_files_raise_audio_error(self):
        with self.assertRaises(AudioError):
            decode_audio("/definitely/not/a/real/sound.wav")
        with tempfile.TemporaryDirectory() as tmp:
            garbage = Path(tmp) / "garbage.ogg"
            garbage.write_bytes(b"this is not an ogg file")
            with self.assertRaises(AudioError):
                decode_audio(garbage)

    def test_wav_fallback_resamples_and_downmixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stereo22k.wav"
            with wave.open(str(path), "wb") as handle:
                handle.setnchannels(2)
                handle.setsampwidth(2)
                handle.setframerate(22050)
                frames = b"".join(struct.pack("<hh", 1000, 3000) for _ in range(100))
                handle.writeframes(frames)
            decoded = _decode_wav_fallback(path)
            self.assertAlmostEqual(len(decoded), 200, delta=2)
            self.assertTrue(all(v == 2000 for v in decoded))

    def test_wav_fallback_rejects_non_16_bit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "8bit.wav"
            with wave.open(str(path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(1)
                handle.setframerate(44100)
                handle.writeframes(b"\x80" * 20)
            with self.assertRaises(AudioError):
                _decode_wav_fallback(path)


class EngineTests(unittest.TestCase):
    class RecordingSink:
        def __init__(self, fail_first_write=False):
            self.writes = []
            self.opens = 0
            self.closes = 0
            self.fail_first_write = fail_first_write

        def open(self):
            self.opens += 1

        def write(self, data):
            if self.fail_first_write:
                self.fail_first_write = False
                raise AudioError("simulated output failure")
            self.writes.append(data)

        def close(self):
            self.closes += 1

    def test_engine_plays_through_sink_and_cleans_up(self):
        sinks = []

        def factory():
            sink = self.RecordingSink()
            sinks.append(sink)
            return sink

        engine = AudioEngine(sink_factory=factory, chunk_frames=64)
        ramp = samples_from([min(i * 100, 30000) for i in range(200)])
        self.assertTrue(engine.submit(ramp, gain=0.5, pitch_factor=1.0))
        self.assertTrue(engine.busy)
        self.assertTrue(wait_until(
            lambda: sinks and sum(len(w) for w in sinks[0].writes) >= 200 * 4 and not engine.busy
        ))
        data = b"".join(sinks[0].writes)
        left = left_channel(data)
        self.assertEqual(left[0], 0)
        self.assertEqual(left[1], 50)
        self.assertEqual(left[2], 100)
        self.assertEqual(sinks[0].opens, 1)
        self.assertIsNone(engine.last_error)
        engine.stop()
        self.assertEqual(sinks[0].closes, 1)
        self.assertFalse(engine.submit(ramp, 0.5, 1.0))  # engine is shut down

    def test_engine_recovers_after_output_failure(self):
        state = {"fail": True}
        sinks = []

        class FlakySink(self.RecordingSink):
            def write(self, data):
                if state["fail"]:
                    raise AudioError("simulated output failure")
                self.writes.append(data)

        def factory():
            sink = FlakySink()
            sinks.append(sink)
            return sink

        engine = AudioEngine(sink_factory=factory, chunk_frames=32)
        samples = samples_from([1000] * 80)
        self.assertTrue(engine.submit(samples, 0.5, 1.0))
        self.assertTrue(wait_until(lambda: engine.last_error == "simulated output failure"))
        self.assertTrue(wait_until(lambda: not engine.busy))
        self.assertEqual(sinks[0].opens, 1)
        self.assertEqual(sinks[0].closes, 1)

        state["fail"] = False
        self.assertTrue(engine.submit(samples, 0.5, 1.0))
        self.assertTrue(wait_until(
            lambda: len(sinks) == 2 and sum(len(w) for w in sinks[1].writes) >= 80 * 4
        ))
        self.assertIsNone(engine.last_error)
        self.assertEqual(sinks[1].opens, 1)
        engine.stop()
        self.assertEqual(sinks[1].closes, 1)

    def test_engine_play_missing_file_sets_error(self):
        engine = AudioEngine(sink_factory=lambda: self.RecordingSink())
        self.assertFalse(engine.play("/no/such/keytock-sound.wav", 0.5, 1.0))
        self.assertIn("not found", (engine.last_error or "").lower())
        engine.stop()

    def test_engine_play_real_builtin_through_fake_sink(self):
        sinks = []
        engine = AudioEngine(sink_factory=lambda: sinks.append(self.RecordingSink()) or sinks[-1],
                              chunk_frames=256)
        self.assertTrue(engine.play(SOUNDS_DIR / "mechanical" / "escape.wav", 0.8, 1.1))
        self.assertTrue(wait_until(
            lambda: sinks and sum(len(w) for w in sinks[0].writes) >= 1000 and not engine.busy
        ))
        self.assertIsNone(engine.last_error)
        engine.stop()


if __name__ == "__main__":
    unittest.main()
