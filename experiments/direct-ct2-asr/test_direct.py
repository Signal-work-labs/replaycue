import os
from pathlib import Path
import unittest
import numpy as np
from direct import features, resample, speech_spans, choose_channels, Engine, transcribe

class DSP(unittest.TestCase):
    def test_features_shape_and_finite(self):
        result = features(np.zeros(16000, np.float32))
        self.assertEqual(result.shape, (80, 3000))
        self.assertTrue(np.isfinite(result).all())

    def test_resample_keeps_time_and_rejects_alias(self):
        t = np.arange(48000)/48000
        low = resample(np.sin(2*np.pi*1000*t).astype(np.float32), 48000)
        high = resample(np.sin(2*np.pi*12000*t).astype(np.float32), 48000)
        self.assertEqual(len(low), 16000)
        self.assertLess(np.max(np.abs(low[100:-100] - np.sin(2*np.pi*1000*np.arange(16000)[100:-100]/16000))), .02)
        self.assertLess(np.std(high[100:-100]), .01)

    def test_silence_and_offset(self):
        self.assertEqual(speech_spans(np.zeros(100), 51200), [])
        probabilities = np.r_[np.zeros(188), np.ones(32), np.zeros(20)]
        a,b = speech_spans(probabilities, len(probabilities)*512)[0]
        self.assertGreater(a/16000, 5.5)
        self.assertLess(a/16000, 6.1)
        self.assertGreater(b, a)

    def test_continuous_speech_fails_closed(self):
        with self.assertRaises(ValueError):
            speech_spans(np.ones(1000), 512000)

    def test_duplicate_tracks_require_explicit_mix(self):
        a = np.linspace(-1, 1, 16000).astype(np.float32)
        with self.assertRaises(ValueError):
            choose_channels([a, a*.99])
        self.assertEqual(len(choose_channels([a,a*.99], True)),1)
        self.assertEqual(len(choose_channels([a,-a])),2)

    def test_input_bound(self):
        with self.assertRaises(ValueError):
            features(np.zeros(480000,np.float32))


@unittest.skipUnless(os.environ.get("REPLAYCUE_SPEECH_FIXTURE"), "verified speech fixture required")
class ActualInference(unittest.TestCase):
    def test_public_speech_explicit_mono(self):
        engine = Engine(Path(os.environ["REPLAYCUE_MODEL"]), Path(os.environ["REPLAYCUE_VAD"]))
        source = Path(os.environ["REPLAYCUE_SPEECH_FIXTURE"])
        decoder = Path(os.environ["REPLAYCUE_DECODER"])
        with self.assertRaisesRegex(ValueError,"near-duplicate"):
            transcribe(source,decoder,engine)
        words = transcribe(source,decoder,engine,True)
        self.assertEqual({w["speaker"] for w in words},{"Speaker 1"})
        text = "".join(w["word"] for w in words).lower()
        self.assertIn("your country can do for you", text)
        self.assertTrue(all(0 <= w["start"] <= w["end"] <= 11.1 for w in words))
        # A full silent input must not produce an invented transcript.
        self.assertEqual(engine.words(np.zeros(16000,np.float32)), [])
