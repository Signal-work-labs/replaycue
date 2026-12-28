import os
from pathlib import Path
import unittest
import wave
import json
import subprocess
from unittest.mock import patch
import tempfile
import numpy as np
from direct import group_tokens, features, resample, speech_spans, choose_channels, Engine, transcribe, plan_chunks, join_chunk_words, verify, RATE, MAX_CLIP, read_pcm, PCM_BLOCK_FRAMES, MAX_RECORDING_SECONDS, MAX_PCM_BYTES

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

    def test_continuous_speech_has_no_gap_and_bounded_clips(self):
        length = 110 * RATE
        probabilities = np.ones((length + 511)//512)
        spans = speech_spans(probabilities, length)
        self.assertEqual(spans, [(0, length)])
        chunks = list(plan_chunks(spans, probabilities))
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0][2], 0)
        self.assertEqual(chunks[-1][3], length)
        for a,b,c,d in chunks:
            self.assertTrue(0 <= a <= c < d <= b <= length)
            self.assertLessEqual(b-a, MAX_CLIP)
        for first, second in zip(chunks, chunks[1:]):
            self.assertEqual(first[3], second[2])
            self.assertGreater(first[1], second[0])

    def test_seam_joins_matching_hypotheses_without_duplicate_words(self):
        words = [(22.0,22.3," prior"), (22.3,22.6," same"),
                 (22.6,23.0," phrase."), (23.0,23.8," uncertain")]
        clip = [(22.31,22.61," Same"), (22.61,23.02," phrase"),
                (23.02,23.8," next"), (23.8,24.2," word")]
        join_chunk_words(words, clip, 23*RATE,25*RATE,21*RATE)
        self.assertEqual([w[2].strip() for w in words], ["prior","same","phrase.","next","word"])
        self.assertTrue(all(x[1] <= y[0] for x,y in zip(words, words[1:])))

    def test_ambiguous_seam_rejected(self):
        words = [(22.,22.5," first"),(22.5,23.," version")]
        with self.assertRaisesRegex(ValueError,"ambiguous"):
            join_chunk_words(words, [(22.,22.5," second"),(22.5,23.," guess"),
                              (23.,24.," result")],23*RATE,25*RATE,21*RATE)

    def test_utf8_byte_pieces_preserve_exact_text_and_indices(self):
        class ByteTokenizer:
            def decode(self, tokens, skip_special_tokens=False):
                raw = {0: b" ", 1: "क".encode()[:1], 2: "क".encode()[1:],
                       3: "ा".encode(), 4: b" next"}
                return b"".join(raw[token] for token in tokens).decode("utf-8", errors="replace")
        tokenizer = ByteTokenizer()
        self.assertEqual(group_tokens(tokenizer, [0,1,2,3,4]),
                         [[0,4," का"], [4,5," next"]])
        with self.assertRaisesRegex(ValueError, "decoding disagrees"):
            group_tokens(tokenizer, [1])

    def test_hindi_seam_does_not_discard_vowel_marks(self):
        words = [(22.,22.5," का"), (22.5,23.," एक")]
        clip = [(22.,22.5," की"), (22.5,23.," एक"), (23.,24.," शब्द")]
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            join_chunk_words(words, clip, 23*RATE,25*RATE,21*RATE)

    def test_duplicate_tracks_require_explicit_mix(self):
        a = np.linspace(-1, 1, 16000).astype(np.float32)
        with self.assertRaises(ValueError):
            choose_channels([a, a*.99])
        self.assertEqual(len(choose_channels([a,a*.99], True)),1)
        self.assertEqual(len(choose_channels([a,-a])),2)

    def test_blockwise_pcm_reads_exact_samples(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"input.wav"
            original = np.arange(PCM_BLOCK_FRAMES+35, dtype=np.int32).astype("<i2")
            with wave.open(str(path), "wb") as w:
                w.setparams((1,2,RATE,0,"NONE","not compressed"))
                w.writeframes(original.tobytes())
            np.testing.assert_array_equal(read_pcm(path, RATE, len(original)),
                                          original.astype(np.float32)/32768)
            with path.open("r+b") as f:
                f.truncate(path.stat().st_size-2)
            with self.assertRaisesRegex(ValueError,"truncated"):
                read_pcm(path,RATE,len(original))

    def test_transcribe_checks_bounds_before_reading_pcm(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)/"source.wav"
            source.write_bytes(b"input")
            for meta in [
                {"channels":1,"sample_rate":RATE,"frames":RATE*(MAX_RECORDING_SECONDS+1)},
                {"channels":2,"sample_rate":96000,"frames":96000*MAX_RECORDING_SECONDS},
            ]:
                with self.subTest(meta=meta), patch("direct.subprocess.run") as runner, patch("direct.read_pcm") as reader:
                    runner.return_value.stdout = json.dumps(meta).encode()
                    with self.assertRaisesRegex(ValueError,"duration or PCM byte limit"):
                        transcribe(source,Path("/fake-decoder"),object())
                    reader.assert_not_called()
                    args=runner.call_args.args[0]
                    self.assertEqual(args[-4:], ["--max-seconds",str(MAX_RECORDING_SECONDS),"--max-pcm-bytes",str(MAX_PCM_BYTES)])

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


@unittest.skipUnless(os.environ.get("REPLAYCUE_PHONE_FIXTURE"), "verified phone speech fixture required")
class PhoneSpeechRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Engine(Path(os.environ["REPLAYCUE_MODEL"]), Path(os.environ["REPLAYCUE_VAD"]))
        cls.crop_dir = tempfile.TemporaryDirectory(prefix="phone-crop-")
        cls.addClassCleanup(cls.crop_dir.cleanup)
        cls.crop = Path(cls.crop_dir.name)/"phone-110s.wav"
        source = Path(os.environ["REPLAYCUE_PHONE_FIXTURE"])
        verify(source, "4aa8dbc00718617339a95f41727d74ae44db1df1e89ca781ecb23636de25224d", 16*1024*1024)
        with tempfile.TemporaryDirectory(prefix="phone-regression-") as temp:
            result = subprocess.run(
                [os.environ["REPLAYCUE_DECODER"], str(source), temp],
                check=True, timeout=180, capture_output=True,
                env={"PATH":"/usr/bin:/bin","HOME":temp,"TMPDIR":temp},
            )
            meta = json.loads(result.stdout)
            with wave.open(str(Path(temp)/"channel-1.wav"), "rb") as w:
                rate = w.getframerate()
                if (w.getnchannels(), w.getsampwidth(), rate, w.getnframes()) != (
                        1, 2, meta["sample_rate"], meta["frames"]) or meta["channels"] != 1:
                    raise ValueError("incorrect regression fixture")
                if not 8000 <= rate <= 96000 or w.getnframes() < 137*rate:
                    raise ValueError("incorrect regression fixture duration")
                w.setpos(27*rate)
                data = w.readframes(110*rate)
                if len(data) != 110*rate*2:
                    raise ValueError("incorrect crop length")
                with wave.open(str(cls.crop), "wb") as writer:
                    writer.setparams((1,2,rate,0,"NONE","not compressed"))
                    writer.writeframes(data)
                pcm = np.frombuffer(data, "<i2").astype(np.float32)/32768
            cls.audio = resample(pcm, rate)
        if len(cls.audio) != 110 * RATE:
            raise ValueError("incorrect regression fixture duration")

    def test_phone_speech_coverage_and_state_reset(self):
        spans = self.engine.spans(self.audio)
        self.assertGreaterEqual(sum(b-a for a,b in spans)/RATE, 105)
        self.assertEqual(self.engine.spans(np.zeros(10*RATE,np.float32)), [])
        self.assertEqual(self.engine.spans(self.audio), spans)

    def test_long_speech_alignment_and_seams(self):
        result = transcribe(self.crop, Path(os.environ["REPLAYCUE_DECODER"]), self.engine)
        self.assertEqual({w["speaker"] for w in result}, {"Speaker 1"})
        words = [(w["start"],w["end"],w["word"]) for w in result]
        self.assertGreater(len(words), 150)
        self.assertLess(words[0][0], 3)
        self.assertGreater(words[-1][1], 105)
        self.assertTrue(all(0 <= a <= b <= 110 for a,b,_ in words))
        self.assertTrue(all(x[1] <= y[0] + .002 for x,y in zip(words, words[1:])))
        # Every 24-second interval must contain words; a passing alignment
        # does not assert word-level ground truth or diarization accuracy.
        for offset in range(0, 96, 24):
            self.assertTrue(any(offset <= a < offset+24 for a,_,_ in words))
