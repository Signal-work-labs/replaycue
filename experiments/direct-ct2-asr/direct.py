"""Isolated English-only direct CTranslate2 experiment; not a worker provider."""
from __future__ import annotations

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import tempfile
import wave

import ctranslate2 as ct2
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

RATE = 16000
MAX_CLIP = RATE * 28
HASHES = {
    "config.json": "14b1b421a90349bc551b881461426b561a874049cb9e4c4864f2ca384f6a7cc5",
    "model.bin": "1a5afae06a4db91c975c9a9d78be5cc110ee4ea022ad57d55492e4550e936b2a",
    "tokenizer.json": "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df",
    "vocabulary.txt": "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf",
}
VAD_HASH = "4cbf549b8326f60f80f2536d9eefeb450a9abe83365a098031c89719f1be17d2"


def verify(path: Path, expected: str, max_bytes: int):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= max_bytes:
        raise ValueError("invalid model file")
    with path.open("rb") as file:
        if file_digest(file, "sha256").hexdigest() != expected:
            raise ValueError("model hash mismatch")


def resample(samples: np.ndarray, rate: int) -> np.ndarray:
    """Bounded, windowed-sinc resampling with antialias filtering."""
    if samples.ndim != 1 or not len(samples) or not 8000 <= rate <= 96000:
        raise ValueError("invalid sample layout")
    if rate == RATE:
        return samples
    count = round(len(samples) * RATE / rate)
    output = np.empty(count, np.float32)
    radius = 48
    taps = np.arange(-radius + 1, radius + 1)
    cutoff = min(1, RATE / rate) * 0.94
    for offset in range(0, count, 4096):
        position = np.arange(offset, min(count, offset + 4096)) * (rate / RATE)
        index = np.floor(position).astype(np.int64)[:, None] + taps
        distance = position[:, None] - index
        weight = cutoff * np.sinc(cutoff * distance) * (0.5 + 0.5 * np.cos(np.pi * distance / radius))
        weight *= (np.abs(distance) <= radius) & (index >= 0) & (index < len(samples))
        output[offset:offset + len(position)] = np.sum(samples[np.clip(index, 0, len(samples) - 1)] * weight, axis=1) / weight.sum(axis=1)
    return output


def features(audio: np.ndarray) -> np.ndarray:
    """Whisper log-Mel features: 80 Slaney bands, 400 FFT, 160-sample hop."""
    if not 0 < len(audio) <= MAX_CLIP or not np.isfinite(audio).all():
        raise ValueError("speech clip outside experimental limit")
    a = np.pad(audio, (0, 480000 - len(audio)))
    a = np.pad(a, (200, 200), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(a, 400)[::160][:-1]
    window = np.hanning(401)[:-1].astype(np.float32)
    power = (np.abs(np.fft.rfft(frames * window, axis=-1)) ** 2).T
    mel = np.linspace(0, 15 + 27 * np.log(8) / np.log(6.4), 82)
    hz = np.where(mel < 15, mel * (200 / 3), 1000 * np.exp((mel - 15) * np.log(6.4) / 27))
    bins = np.fft.rfftfreq(400, 1 / RATE)
    weights = np.maximum(0, np.minimum(
        (bins[None, :] - hz[:-2, None]) / np.diff(hz)[:-1, None],
        (hz[2:, None] - bins[None, :]) / np.diff(hz)[1:, None],
    )) * (2 / (hz[2:] - hz[:-2]))[:, None]
    mel_power = weights.astype(np.float32) @ power
    log = np.log10(np.maximum(mel_power, 1e-10))
    return np.ascontiguousarray((np.maximum(log, log.max() - 8) + 4) / 4, dtype=np.float32)


def speech_spans(probabilities: np.ndarray, length: int) -> list[tuple[int, int]]:
    # Maintain clip-local timestamps; never concatenate away silence.
    start = end = None
    spans = []
    for i, value in enumerate(probabilities):
        at = i * 512
        if value >= .5:
            if start is None:
                start = at
            end = None
        elif start is not None and value < .35:
            if end is None:
                end = at
            if at - end >= 5600:
                if end - start >= 1600:
                    spans.append((max(0, start - 4000), min(length, end + 4000)))
                start = end = None
    if start is not None and length - start >= 1600:
        spans.append((max(0, start - 4000), min(length, (end if end is not None else length) + 4000)))
    merged = []
    for left, right in spans:
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        elif right > left:
            merged.append((left, right))
    if any(b - a > MAX_CLIP for a, b in merged):
        raise ValueError("continuous speech exceeds 28 seconds; long-form segmentation not implemented")
    return merged


class Engine:
    def __init__(self, model: Path, vad: Path):
        if set(p.name for p in model.iterdir()) != set(HASHES):
            raise ValueError("unexpected model directory files")
        for name, digest in HASHES.items():
            verify(model / name, digest, 100 * 1024 * 1024)
        verify(vad, VAD_HASH, 5 * 1024 * 1024)
        self.model = ct2.models.Whisper(str(model), device="cpu", compute_type="int8", intra_threads=4)
        self.tokenizer = Tokenizer.from_file(str(model / "tokenizer.json"))
        self.sot = self.tokenizer.token_to_id("<|startoftranscript|>")
        self.no_ts = self.tokenizer.token_to_id("<|notimestamps|>")
        self.eot = self.tokenizer.token_to_id("<|endoftext|>")
        if None in (self.sot, self.no_ts, self.eot) or self.model.is_multilingual:
            raise ValueError("expected a pinned English-only model")
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        self.vad = ort.InferenceSession(str(vad), sess_options=options, providers=["CPUExecutionProvider"])

    def spans(self, audio):
        # Silero v6 model from the existing hash-locked faster-whisper artifact;
        # uses 512 samples + 64 context per step and recurrent h/c outputs.
        padded = np.pad(audio, (0, (-len(audio)) % 512)).reshape(-1, 512)
        previous = np.zeros((len(padded), 64), dtype=np.float32)
        previous[1:] = padded[:-1, -64:]
        batch = np.concatenate((previous, padded), axis=1)
        h = np.zeros((1, 1, 128), np.float32)
        c = np.zeros_like(h)
        parts = []
        for i in range(0, len(batch), 10000):
            probs, h, c = self.vad.run(None, {"input": batch[i:i+10000], "h": h, "c": c})
            parts.append(probs.reshape(-1))
        probs = np.concatenate(parts)
        if len(probs) != len(batch) or not np.isfinite(probs).all() or np.any((probs < 0) | (probs > 1)):
            raise ValueError("invalid VAD output")
        return speech_spans(probs, len(audio))

    def words(self, audio):
        words = []
        for start, end in self.spans(audio):
            clip = audio[start:end]
            mel = ct2.StorageView.from_array(features(clip)[None, ...])
            enc = self.model.encode(mel)
            generated = self.model.generate(enc, [[self.sot, self.no_ts]], beam_size=5, return_no_speech_prob=True)[0]
            tokens = list(generated.sequences_ids[0])
            if tokens and tokens[-1] == self.eot:
                tokens.pop()
            if any(not 0 <= t < self.eot for t in tokens):
                raise ValueError("unexpected special token in text output")
            if not tokens:
                raise ValueError("speech detected but model produced no text")
            if generated.no_speech_prob > .6:
                raise ValueError("speech detector and ASR disagree")
            aligned = self.model.align(enc, [self.sot], [tokens], min(3000, (len(clip)+159)//160))[0]
            jumps = {}
            for token_index, frame in aligned.alignments:
                jumps.setdefault(token_index, frame * .02)
            if not all(i in jumps for i in range(len(tokens)+1)):
                raise ValueError("incomplete word alignment")
            groups = []
            # Only English, single-token Unicode pieces for now. Reject an
            # ambiguous byte-token split rather than invent evidence timing.
            for i, token in enumerate(tokens):
                value = self.tokenizer.decode([token], skip_special_tokens=False)
                if not value or "\ufffd" in value:
                    raise ValueError("ambiguous token boundary")
                if value.startswith(" ") or not groups:
                    groups.append([i, i+1, value])
                else:
                    groups[-1][1] = i+1
                    groups[-1][2] += value
            if "".join(g[2] for g in groups) != self.tokenizer.decode(tokens, skip_special_tokens=False):
                raise ValueError("token decoding disagrees")
            for i, j, word in groups:
                a, b = start/RATE + jumps[i], start/RATE + jumps[j]
                if not start/RATE <= a < end/RATE or not a <= b <= end/RATE + .04 or (words and a < words[-1][1] - .002):
                    raise ValueError("invalid alignment bounds")
                words.append((round(a, 3), round(min(b, end/RATE), 3), word))
        return words


def choose_channels(channels: list[np.ndarray], mix_stereo: bool = False):
    if len(channels) == 1:
        return channels
    if len(channels) != 2 or channels[0].shape != channels[1].shape:
        raise ValueError("invalid channel layout")
    a, b = channels
    if mix_stereo:
        return [(a+b)*.5]
    # Nearly identical tracks are ambiguous, not evidence of two speakers.
    # Explicit mix is opt-in. Independent telephony channels remain separate.
    difference = np.sqrt(np.mean((a-b)**2))
    level = max(np.sqrt(np.mean(a*a)), np.sqrt(np.mean(b*b)))
    if level > 0 and difference / level < .08:
        raise ValueError("near-duplicate stereo tracks; explicit mono mix required")
    return channels


def transcribe(source: Path, decoder: Path, engine: Engine, mix_stereo: bool = False):
    if not source.is_file() or source.is_symlink() or not 0 < source.stat().st_size <= 512*1024*1024:
        raise ValueError("invalid recording")
    with tempfile.TemporaryDirectory(prefix="ct2-test-") as temp:
        target = Path(temp)
        p = subprocess.run([str(decoder.resolve()), str(source.resolve()), temp], check=True,
                           timeout=180, capture_output=True, env={"PATH":"/usr/bin:/bin","HOME":temp,"TMPDIR":temp})
        meta = json.loads(p.stdout)
        n, rate, frames = meta["channels"], meta["sample_rate"], meta["frames"]
        if type(n) is not int or n not in (1, 2) or type(rate) is not int or not 8000 <= rate <= 96000 or type(frames) is not int or not 0 < frames <= rate*60:
            raise ValueError("experimental input limited to 60 seconds")
        channels = []
        for i in range(n):
            with wave.open(str(target / f"channel-{i+1}.wav"), "rb") as w:
                if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) != (1,2,rate,frames):
                    raise ValueError("decoder metadata mismatch")
                samples = np.frombuffer(w.readframes(frames), dtype="<i2").astype(np.float32)/32768
            channels.append(samples)
        result = []
        for i, samples in enumerate(choose_channels(channels, mix_stereo)):
            for a,b,word in engine.words(resample(samples,rate)):
                result.append({"speaker": f"Speaker {i+1}", "start": a, "end": b, "word": word})
        if not result:
            raise ValueError("no speech")
        return sorted(result, key=lambda w:(w["start"],w["speaker"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("source", "decoder", "model", "vad"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--mix-stereo", action="store_true")
    args = parser.parse_args()
    print(json.dumps(transcribe(args.source,args.decoder,Engine(args.model,args.vad),args.mix_stereo),ensure_ascii=False))
