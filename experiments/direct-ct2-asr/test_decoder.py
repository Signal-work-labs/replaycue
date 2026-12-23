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

    def wav(self, channels):
        path = self.root / "source.wav"
        samples = [(i % 1000, -(i % 1000)) for i in range(16000)]
        with wave.open(str(path), "wb") as writer:
            writer.setparams((channels, 2, 16000, 0, "NONE", "not compressed"))
            writer.writeframes(b"".join(struct.pack("<" + "h" * channels, *frame[:channels]) for frame in samples))
        return path

    def run_decoder(self, source):
        return subprocess.run([BIN, str(source), str(self.out)], capture_output=True, timeout=20)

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
