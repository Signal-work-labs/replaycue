"""Isolated direct CTranslate2 experiment; multilingual quality is unproven."""
from __future__ import annotations

import argparse
import unicodedata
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
# Experimental job bounds: 10 minutes, 120 MiB PCM including both tracks.
# A 600s stereo 48kHz call fits; very high sample-rate recordings may not.
MAX_RECORDING_SECONDS = 600
MAX_PCM_BYTES = 120 * 1024 * 1024
PCM_BLOCK_FRAMES = 262_144
MAX_WORDS = 100_000
VAD_WINDOW = 512
VAD_CONTEXT = 64
CHUNK_CONTEXT = RATE * 2
MAX_CORE = MAX_CLIP - 2 * CHUNK_CONTEXT
HASHES = {
    "config.json": "14b1b421a90349bc551b881461426b561a874049cb9e4c4864f2ca384f6a7cc5",
    "model.bin": "1a5afae06a4db91c975c9a9d78be5cc110ee4ea022ad57d55492e4550e936b2a",
    "tokenizer.json": "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df",
    "vocabulary.txt": "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf",
}
MULTILINGUAL_TINY_HASHES = {
    "config.json": "a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8",
    "model.bin": "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}
MULTILINGUAL_SMALL_HASHES = {
    **MULTILINGUAL_TINY_HASHES,
    "config.json": "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828",
    "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
}
MODEL_HASHES = {
    "english": HASHES,
    "multilingual-tiny": MULTILINGUAL_TINY_HASHES,
    "multilingual-small": MULTILINGUAL_SMALL_HASHES,
}
VAD_HASH = "59892301a48e373121ff29ef512598b4e5ff7ebba1a461e05d490fb3c21b354b"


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
    return merged


def plan_chunks(spans, probabilities):
    """Cover every retained sample with disjoint cores and bounded context.

    Prefer a low-activity window among the last two seconds before a
    forced cut. Adjacent clips share context for word-alignment reconciliation.
    """
    for left, right in spans:
        if right - left <= MAX_CLIP:
            yield left, right, left, right
            continue
        cursor = left
        while right - cursor > MAX_CORE:
            limit = min(cursor + MAX_CORE, right - RATE * 6)
            lo = (max(cursor + VAD_WINDOW, limit - CHUNK_CONTEXT) + VAD_WINDOW - 1) // VAD_WINDOW
            hi = limit // VAD_WINDOW
            if hi > lo:
                cut = (lo + int(np.argmin(probabilities[lo:hi+1]))) * VAD_WINDOW
            else:
                cut = limit
            yield max(left, cursor - CHUNK_CONTEXT), min(right, cut + CHUNK_CONTEXT), cursor, cut
            cursor = cut
        if cursor < right:
            yield max(left, cursor - CHUNK_CONTEXT), right, cursor, right


def join_chunk_words(words, clip_words, seam, previous_end, start):
    """Join overlapping hypotheses only at a corroborated two-word anchor.

    Prefer the anchor nearest the planned seam, but keep original timestamps.
    Without a matching, non-overlapping splice, reject rather than guess.
    """
    if not words or start >= previous_end:
        if words and clip_words and clip_words[0][0] < words[-1][1] - .002:
            raise ValueError("invalid non-overlapping chunk timings")
        words.extend(clip_words)
        return
    def normalized(w):
        return "".join(c for c in unicodedata.normalize("NFC", w[2].casefold()) if unicodedata.category(c)[0] in "LMN" or c == "'")

    candidates = []
    # Only the overlap plus a small tolerance is eligible, not repeated
    # phrases somewhere else in the recording.
    for i in range(max(1, len(words)-100), len(words)):
        a, b, _ = words[i]
        if words[i-1][0] < start/RATE:
            continue
        if b > previous_end/RATE:
            continue
        for j in range(1, len(clip_words)):
            x, y, _ = clip_words[j]
            if y > previous_end/RATE:
                break
            if any(not normalized(words[k]) or normalized(words[k]) != normalized(clip_words[l])
                   or abs(words[k][0] - clip_words[l][0]) > .5
                   or abs(words[k][1] - clip_words[l][1]) > .5
                   for k, l in ((i-1,j-1),(i,j))):
                continue
            if j+1 >= len(clip_words) or clip_words[j+1][0] < b - .002:
                continue
            candidates.append((abs(b-seam/RATE), i, j))
    if not candidates:
        raise ValueError("ambiguous word alignment across chunk boundary")
    _, i, j = min(candidates)
    words[i+1:] = clip_words[j+1:]

def group_tokens(tokenizer, tokens):
    """Reassemble split UTF-8 pieces without losing their token alignment."""
    groups = []
    begin = 0
    for stop in range(1, len(tokens)+1):
        value = tokenizer.decode(tokens[begin:stop], skip_special_tokens=False)
        if not value or "\ufffd" in value:
            if stop - begin > 16:
                raise ValueError("ambiguous Unicode token boundary")
            continue
        if value[0].isspace() or not groups:
            groups.append([begin, stop, value])
        else:
            groups[-1][1] = stop
            groups[-1][2] += value
        begin = stop
    if begin != len(tokens) or "".join(g[2] for g in groups) != tokenizer.decode(tokens, skip_special_tokens=False):
        raise ValueError("token decoding disagrees")
    return groups


class Engine:
    def __init__(self, model: Path, vad: Path, model_kind: str = "english", language: str = "en"):
        if model_kind not in MODEL_HASHES or language not in ("en", "hi", "auto") or model_kind == "english" and language != "en":
            raise ValueError("unsupported experimental model/language")
        hashes = MODEL_HASHES[model_kind]
        self.language = language
        if set(p.name for p in model.iterdir()) != set(hashes):
            raise ValueError("unexpected model directory files")
        for name, digest in hashes.items():
            verify(model / name, digest, (500 if model_kind == "multilingual-small" and name == "model.bin" else 100) * 1024 * 1024)
        verify(vad, VAD_HASH, 5 * 1024 * 1024)
        self.model = ct2.models.Whisper(str(model), device="cpu", compute_type="int8", intra_threads=4)
        self.tokenizer = Tokenizer.from_file(str(model / "tokenizer.json"))
        self.sot = self.tokenizer.token_to_id("<|startoftranscript|>")
        self.no_ts = self.tokenizer.token_to_id("<|notimestamps|>")
        self.eot = self.tokenizer.token_to_id("<|endoftext|>")
        if None in (self.sot, self.no_ts, self.eot) or self.model.is_multilingual != (model_kind != "english"):
            raise ValueError("unexpected pinned model type")
        self.transcribe_token = self.tokenizer.token_to_id("<|transcribe|>")
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        self.vad = ort.InferenceSession(str(vad), sess_options=options, providers=["CPUExecutionProvider"])

    def probabilities(self, audio: np.ndarray) -> np.ndarray:
        # Official Silero VAD v6.3 16k ONNX. Sequential windows share the
        # recurrent state and context only within this recording/channel.
        if audio.ndim != 1 or not 0 < len(audio) <= MAX_RECORDING_SECONDS * RATE or not np.isfinite(audio).all():
            raise ValueError("invalid VAD input")
        padded = np.pad(audio, (0, (-len(audio)) % VAD_WINDOW)).astype(np.float32, copy=False)
        state = np.zeros((2, 1, 128), np.float32)
        context = np.zeros(VAD_CONTEXT, np.float32)
        rate = np.array(RATE, dtype=np.int64)
        probs = np.empty(len(padded) // VAD_WINDOW, np.float32)
        for i, offset in enumerate(range(0, len(padded), VAD_WINDOW)):
            window = padded[offset:offset + VAD_WINDOW]
            value, state = self.vad.run(None, {
                "input": np.concatenate((context, window))[None, :],
                "state": state, "sr": rate,
            })
            if (value.shape != (1, 1) or not np.isfinite(value).all()
                    or not 0 <= value[0, 0] <= 1 or state.shape != (2, 1, 128)
                    or state.dtype != np.float32 or not np.isfinite(state).all()):
                raise ValueError("invalid VAD output")
            probs[i] = value[0, 0]
            context = window[-VAD_CONTEXT:]
        return probs

    def spans(self, audio):
        return speech_spans(self.probabilities(audio), len(audio))

    def words(self, audio):
        probs = self.probabilities(audio)
        words = []
        previous_end = 0
        for start, end, core_start, core_end in plan_chunks(
                speech_spans(probs, len(audio)), probs):
            clip = audio[start:end]
            clip_words = []
            mel = ct2.StorageView.from_array(features(clip)[None, ...])
            enc = self.model.encode(mel)
            prompt = [self.sot]
            if self.model.is_multilingual:
                lang = self.language
                if lang == "auto":
                    detected, confidence = self.model.detect_language(enc)[0][0]
                    if detected not in ("<|en|>", "<|hi|>") or confidence < .5:
                        raise ValueError("unsupported or uncertain detected language")
                    lang = detected[2:-2]
                language_token = self.tokenizer.token_to_id(f"<|{lang}|>")
                if language_token is None or self.transcribe_token is None:
                    raise ValueError("model has no requested language")
                prompt.extend([language_token, self.transcribe_token])
            generated = self.model.generate(enc, [prompt + [self.no_ts]], beam_size=5, return_no_speech_prob=True)[0]
            tokens = list(generated.sequences_ids[0])
            if tokens and tokens[-1] == self.eot:
                tokens.pop()
            if any(not 0 <= t < self.eot for t in tokens):
                raise ValueError("unexpected special token in text output")
            if not tokens:
                raise ValueError("speech detected but model produced no text")
            if generated.no_speech_prob > .6:
                raise ValueError("speech detector and ASR disagree")
            aligned = self.model.align(enc, prompt, [tokens], min(3000, (len(clip)+159)//160))[0]
            jumps = {}
            for token_index, frame in aligned.alignments:
                jumps.setdefault(token_index, frame * .02)
            if not all(i in jumps for i in range(len(tokens)+1)):
                raise ValueError("incomplete word alignment")
            groups = group_tokens(self.tokenizer, tokens)
            for i, j, word in groups:
                a, b = start/RATE + jumps[i], start/RATE + jumps[j]
                if not start/RATE <= a < end/RATE or not a <= b <= end/RATE + .04 or (clip_words and a < clip_words[-1][1] - .002):
                    raise ValueError("invalid alignment bounds")
                clip_words.append((round(a, 3), round(min(b, end/RATE), 3), word))
            join_chunk_words(words, clip_words, core_start, previous_end, start)
            if len(words) > MAX_WORDS:
                raise ValueError("transcript exceeds word limit")
            previous_end = end
        return words


def choose_channels(channels: list[np.ndarray], mix_stereo: bool = False):
    if len(channels) == 1:
        return channels
    if len(channels) != 2 or channels[0].shape != channels[1].shape or not len(channels[0]):
        raise ValueError("invalid channel layout")
    a, b = channels
    if mix_stereo:
        return [(a+b)*.5]
    # Nearly identical tracks are ambiguous, not evidence of two speakers.
    # Explicit mix is opt-in. Independent telephony channels remain separate.
    # Blockwise energies: avoid several whole-recording float temporaries.
    delta_energy = a_energy = b_energy = 0.
    for offset in range(0, len(a), PCM_BLOCK_FRAMES):
        aa, bb = a[offset:offset+PCM_BLOCK_FRAMES], b[offset:offset+PCM_BLOCK_FRAMES]
        delta = aa-bb
        delta_energy += float(np.dot(delta, delta))
        a_energy += float(np.dot(aa, aa))
        b_energy += float(np.dot(bb, bb))
    difference = np.sqrt(delta_energy / len(a))
    level = max(np.sqrt(a_energy / len(a)), np.sqrt(b_energy / len(b)))
    if level > 0 and difference / level < .08:
        raise ValueError("near-duplicate stereo tracks; explicit mono mix required")
    return channels


def read_pcm(path: Path, rate: int, frames: int) -> np.ndarray:
    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid decoder output")
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) != (1, 2, rate, frames):
            raise ValueError("decoder metadata mismatch")
        samples = np.empty(frames, dtype=np.float32)
        for offset in range(0, frames, PCM_BLOCK_FRAMES):
            count = min(PCM_BLOCK_FRAMES, frames-offset)
            data = w.readframes(count)
            if len(data) != count * 2:
                raise ValueError("truncated decoder PCM")
            samples[offset:offset+count] = np.frombuffer(data, dtype="<i2")
        samples *= np.float32(1/32768)
        return samples


def transcribe_result(source: Path, decoder: Path, engine: Engine, mix_stereo: bool = False):
    if not source.is_file() or source.is_symlink() or not 0 < source.stat().st_size <= 512*1024*1024:
        raise ValueError("invalid recording")
    with tempfile.TemporaryDirectory(prefix="ct2-test-") as temp:
        target = Path(temp)
        p = subprocess.run([str(decoder.resolve()), str(source.resolve()), temp,
                            "--max-seconds", str(MAX_RECORDING_SECONDS),
                            "--max-pcm-bytes", str(MAX_PCM_BYTES)], check=True,
                           timeout=180, capture_output=True, env={"PATH":"/usr/bin:/bin","HOME":temp,"TMPDIR":temp})
        meta = json.loads(p.stdout)
        n, rate, frames = meta["channels"], meta["sample_rate"], meta["frames"]
        if (type(n) is not int or n not in (1, 2) or type(rate) is not int
                or not 8000 <= rate <= 96000 or type(frames) is not int
                or not 0 < frames <= rate * MAX_RECORDING_SECONDS
                or frames * n * 2 > MAX_PCM_BYTES):
            raise ValueError("recording exceeds experimental duration or PCM byte limit")
        channels = [read_pcm(target / f"channel-{i+1}.wav", rate, frames) for i in range(n)]
        result = []
        for i, samples in enumerate(choose_channels(channels, mix_stereo)):
            for a,b,word in engine.words(resample(samples,rate)):
                duration = frames / rate
                if not 0 <= a <= b <= duration + .002 or a > duration:
                    raise ValueError("transcript timestamp outside decoded recording")
                result.append({"speaker": f"Speaker {i+1}", "start": a, "end": min(b, duration), "word": word})
                if len(result) > MAX_WORDS:
                    raise ValueError("transcript exceeds word limit")
        if not result:
            raise ValueError("no speech")
        return {"version": 1, "duration_seconds": frames / rate, "stereo": n == 2 and not mix_stereo,
                "words": sorted(result, key=lambda w:(w["start"],w["speaker"]))}


def transcribe(source: Path, decoder: Path, engine: Engine, mix_stereo: bool = False):
    """Retain the original experiment's list-returning entry point."""
    return transcribe_result(source, decoder, engine, mix_stereo)["words"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("source", "decoder", "model", "vad"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--mix-stereo", action="store_true")
    parser.add_argument("--model-kind", choices=tuple(MODEL_HASHES), default="english")
    parser.add_argument("--language", choices=("en", "hi", "auto"), default="en")
    args = parser.parse_args()
    print(json.dumps(transcribe(args.source,args.decoder,Engine(args.model,args.vad,args.model_kind,args.language),args.mix_stereo),ensure_ascii=False))
