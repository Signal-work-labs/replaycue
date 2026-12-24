"""Reproducible synthetic decoder checks; no recordings or models required."""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import wave

BIN = os.environ.get("REPLAYCUE_DECODER")


@unittest.skipUnless(BIN, "set REPLAYCUE_DECODER to the built decoder")
class DecoderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "out"
        self.out.mkdir()

    def wav(self, channels, seconds=1):
        path = self.root / "source.wav"
        samples = [(i % 1000, -(i % 1000)) for i in range(16000)]
        with wave.open(str(path), "wb") as writer:
            writer.setparams((channels, 2, 16000, 0, "NONE", "not compressed"))
            writer.writeframes(b"".join(struct.pack("<" + "h" * channels, *frame[:channels]) for frame in samples)*seconds)
        return path

    def run_decoder(self, source, *limits):
        return subprocess.run([BIN, str(source), str(self.out), *limits], capture_output=True, timeout=20)

    def assert_layout(self, channels):
        process = self.run_decoder(self.wav(channels))
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), {"channels": channels, "frames": 16000, "sample_rate": 16000})
        for idx in range(channels):
            with wave.open(str(self.out / f"channel-{idx+1}.wav"), "rb") as reader:
                self.assertEqual((reader.getnchannels(), reader.getnframes(), reader.getframerate()), (1, 16000, 16000))
                actual = struct.unpack("<16000h", reader.readframes(16000))
                self.assertEqual(actual, tuple((i % 1000) * (-1 if idx else 1) for i in range(16000)))

    def test_mono(self):
        self.assert_layout(1)

    def test_stereo_keeps_channels(self):
        self.assert_layout(2)

    def test_exact_requested_limits(self):
        p = self.run_decoder(self.wav(1), "--max-seconds", "1", "--max-pcm-bytes", "32000")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["frames"], 16000)

    def test_duration_exceeded_before_pcm(self):
        p = self.run_decoder(self.wav(1, 2), "--max-seconds", "1", "--max-pcm-bytes", "128000")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(b"duration limit", p.stderr)
        self.assertEqual(p.stdout, b"")
        self.assertFalse(list(self.out.iterdir()))

    def test_byte_limit_enforced_for_stereo(self):
        p = self.run_decoder(self.wav(2), "--max-seconds", "2", "--max-pcm-bytes", "32000")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(b"PCM byte limit", p.stderr)
        self.assertEqual(p.stdout, b"")
        self.assertFalse(list(self.out.iterdir()))

    def test_invalid_limits_refused(self):
        for seconds, size in [("0","32000"), ("7201","32000"),
                              ("1","1073741825"), ("+1","32000"), ("1","bad")]:
            with self.subTest(seconds=seconds, size=size):
                p = self.run_decoder(self.wav(1), "--max-seconds", seconds, "--max-pcm-bytes", size)
                self.assertEqual(p.returncode, 2)
                self.assertEqual(p.stdout, b"")

    def test_invalid_input(self):
        path = self.root / "invalid.wav"
        path.write_bytes(b"this is not audio")
        self.assertNotEqual(self.run_decoder(path).returncode, 0)

    def test_truncated_audio(self):
        path = self.wav(1)
        path.write_bytes(path.read_bytes()[:10000])
        self.assertNotEqual(self.run_decoder(path).returncode, 0)

    def test_existing_output_is_refused(self):
        (self.out / "existing").write_text("do not overwrite")
        self.assertNotEqual(self.run_decoder(self.wav(1)).returncode, 0)


if __name__ == "__main__":
    unittest.main()
