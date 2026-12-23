"""Opt-in, local-only FFmpeg-free ASR experiment. Not wired into ReplayCue's worker.

An operator supplies the exact trusted binaries and model files. A fresh private
temporary directory owns all decoded audio and output; no network/remote input,
shell expansion, environment secrets or production records are required.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import wave
from dataclasses import dataclass

MAX_INPUT = 512 * 1024 * 1024
MAX_JSON = 10 * 1024 * 1024
MAX_DURATION_MS = 7200 * 1000
TINY_SHA256 = "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f"
VAD_SHA256 = "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987"


@dataclass(frozen=True)
class Moment:
    start_ms: int
    end_ms: int
    speaker: str
    text: str


def checked_file(path: Path, limit: int) -> Path:
    """Reject missing, linked, empty, non-regular or oversized inputs."""
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("expected a bounded local regular file")
    return path.resolve(strict=True)


def verify_hash(path: Path, expected: str, limit: int) -> Path:
    path = checked_file(path, limit)
    with path.open("rb") as inp:
        actual = hashlib.file_digest(inp, "sha256").hexdigest()
    if actual != expected:
        raise ValueError("model checksum mismatch")
    return path


def parse_moments(payload: object, speaker: str, duration_ms: int) -> list[Moment]:
    """Require clip-local, ordered segment timing; never manufacture word timestamps."""
    if not isinstance(payload, dict) or not isinstance(payload.get("transcription"), list):
        raise ValueError("invalid transcription output")
    if not 0 < duration_ms <= MAX_DURATION_MS:
        raise ValueError("invalid audio length")
    result: list[Moment] = []
    previous = -1
    for item in payload["transcription"]:
        if not isinstance(item, dict) or not isinstance(item.get("offsets"), dict) or not isinstance(item.get("text"), str):
            raise ValueError("invalid segment")
        start, end = item["offsets"].get("from"), item["offsets"].get("to")
        if type(start) is not int or type(end) is not int or not 0 <= start <= end <= duration_ms + 100 or start < previous:
            raise ValueError("invalid segment timing")
        text = item["text"].strip()
        if text:
            if start >= duration_ms or end <= start:
                raise ValueError("empty or out-of-bounds speech interval")
            result.append(Moment(start, min(end, duration_ms), speaker, text))
            previous = start
    return result


def transcript_json(call_id: str, moments: list[Moment], stereo: bool) -> dict:
    """Same shape as ReplayCue's Transcript, sorted by time and stable channel order."""
    if not moments:
        raise ValueError("no speech found in the recording")
    ordered = sorted(moments, key=lambda item: (item.start_ms, item.speaker))
    return {
        "call_id": call_id,
        "segments": [
            {"id": i, "start_s": round(item.start_ms / 1000, 2), "speaker": item.speaker, "text": item.text}
            for i, item in enumerate(ordered)
        ],
        "stereo": stereo,
    }


def transcribe(source: Path, decoder: Path, whisper: Path, model: Path, vad: Path, call_id: str) -> dict:
    source = checked_file(source, MAX_INPUT)
    decoder = checked_file(decoder, 150 * 1024 * 1024)
    whisper = checked_file(whisper, 150 * 1024 * 1024)
    model = verify_hash(model, TINY_SHA256, 100 * 1024 * 1024)
    vad = verify_hash(vad, VAD_SHA256, 2 * 1024 * 1024)
    with tempfile.TemporaryDirectory(prefix="replaycue-ffmpegfree-") as temp:
        root = Path(temp)
        decoded = root / "decoded"
        decoded.mkdir(mode=0o700)
        # Explicit local-only process arguments. No inherited API keys, secrets or
        # environment toggles; production sandbox/network policy is a separate gate.
        child_env = {"PATH": "/usr/bin:/bin", "HOME": temp, "TMPDIR": temp, "LC_ALL": "C"}
        process = subprocess.run([str(decoder), str(source), str(decoded)], cwd=temp, env=child_env,
                                 check=True, timeout=180, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        info = json.loads(process.stdout)
        n, rate, frames = info.get("channels"), info.get("sample_rate"), info.get("frames")
        if type(n) is not int or n not in (1, 2) or type(rate) is not int or not 8000 <= rate <= 96000 or type(frames) is not int or not 0 < frames <= rate * 7200:
            raise ValueError("decoder returned invalid audio layout")
        moments: list[Moment] = []
        for idx in range(n):
            channel = checked_file(decoded / f"channel-{idx + 1}.wav", 1024 * 1024 * 1024)
            with wave.open(str(channel), "rb") as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) != (1, 2, rate, frames):
                    raise ValueError("decoded WAV metadata disagrees with decoder result")
            prefix = root / f"result-{idx + 1}"
            subprocess.run([str(whisper), "--model", str(model), "--file", str(channel),
                            "--vad", "--vad-model", str(vad), "--language", "en", "--no-gpu",
                            "--threads", "4", "--output-json", "--output-file", str(prefix), "--no-prints"],
                           cwd=temp, env=child_env, check=True, timeout=1800,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            path = checked_file(prefix.with_suffix(".json"), MAX_JSON)
            with path.open(encoding="utf-8") as f:
                channel_moments = parse_moments(json.load(f), f"Speaker {idx + 1}", round(frames * 1000 / rate))
                moments.extend(channel_moments)
        return transcript_json(call_id, moments, n == 2)


def main() -> None:
    parser = argparse.ArgumentParser(description="ReplayCue offline ASR experiment (tiny English model)")
    for name in ("source", "decoder", "whisper", "model", "vad"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--call-id", default="synthetic-test")
    args = parser.parse_args()
    result = transcribe(args.source, args.decoder, args.whisper, args.model, args.vad, args.call_id)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
