"""Private versioned Unix-stream contract for the isolated ASR candidate."""
from __future__ import annotations

import json
import socket
import struct
import time

MAGIC = b"RCASR001"
LONG_MAGIC = b"RCASR002"
FULL_MAGIC = b"RCASR003"
DIARIZED_MAGIC = b"RCASR004"
HEADER = struct.Struct(">8s4sQ")
LENGTH = struct.Struct(">I")
FORMATS = {b"WAV ": ".wav", b"MP3 ": ".mp3", b"M4A ": ".m4a", b"OGG ": ".ogg",
           b"FLAC": ".flac", b"WEBM": ".webm", b"MP4 ": ".mp4"}
MAX_UPLOAD = 64 * 1024 * 1024
MAX_RESPONSE = 16 * 1024 * 1024
MAX_DURATION = 600
LONG_MAX_UPLOAD = 500 * 1024 * 1024
LONG_MAX_DURATION = 7200
FULL_MAX_DURATION = 8 * 3600
MAX_WORDS = 100_000
MAX_UNCLEAR_AUDIO = 256
BLOCK = 64 * 1024
ERRORS = {"invalid_recording", "no_speech", "unavailable"}


def _timeout(sock, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("ASR request exceeded deadline")
    sock.settimeout(remaining)


def read_exact(sock, size, deadline):
    parts = bytearray()
    while len(parts) < size:
        _timeout(sock, deadline)
        data = sock.recv(min(BLOCK, size-len(parts)))
        if not data:
            raise ValueError("truncated ASR frame")
        parts.extend(data)
    return bytes(parts)


def send(sock, payload, deadline):
    _timeout(sock, deadline)
    sock.sendall(payload)


def require_eof(sock, deadline):
    _timeout(sock, deadline)
    if sock.recv(1):
        raise ValueError("unexpected additional ASR frame data")


def send_json(sock, value, deadline):
    body = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if not 0 < len(body) <= MAX_RESPONSE:
        raise ValueError("ASR response exceeds limit")
    send(sock, LENGTH.pack(len(body)), deadline)
    for offset in range(0, len(body), BLOCK):
        send(sock, body[offset:offset+BLOCK], deadline)
    sock.shutdown(socket.SHUT_WR)


def receive_json(sock, deadline):
    size, = LENGTH.unpack(read_exact(sock, LENGTH.size, deadline))
    if not 0 < size <= MAX_RESPONSE:
        raise ValueError("ASR response exceeds limit")
    data = read_exact(sock, size, deadline)
    require_eof(sock, deadline)
    def unique_pairs(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("duplicate ASR response key")
            out[key] = value
        return out

    def reject_constant(value):
        raise ValueError("nonfinite ASR response value")

    return json.loads(data, object_pairs_hook=unique_pairs, parse_constant=reject_constant)


def validate_result(payload, *, max_duration=MAX_DURATION, diarization=False, allow_partial=False):
    """Validate evidence before handing it to the existing analysis pipeline."""
    if not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] not in (1, 2, 3):
        raise ValueError("invalid ASR response version")
    if set(payload) == {"version", "error"} and isinstance(payload["error"], str) and payload["error"] in ERRORS:
        if payload["error"] == "no_speech":
            raise ValueError("no speech found in the recording")
        if payload["error"] == "invalid_recording":
            raise ValueError("recording rejected by isolated ASR")
        raise RuntimeError("isolated ASR unavailable")
    partial = payload["version"] == 3
    expected_keys = {"version", "duration_seconds", "stereo", "words"} | ({"unclear_audio"} if partial else set())
    if (partial and (not allow_partial or diarization)) or (not partial and payload["version"] != (2 if diarization else 1)) or set(payload) != expected_keys:
        raise ValueError("invalid ASR response shape")
    duration, stereo, words = payload["duration_seconds"], payload["stereo"], payload["words"]
    if type(duration) not in (int, float) or not 0 < duration <= max_duration:
        raise ValueError("invalid ASR duration")
    if type(stereo) is not bool or not isinstance(words, list) or not 0 < len(words) <= MAX_WORDS:
        raise ValueError("invalid ASR channels or word count")
    last = {}
    previous = None
    allowed = ("Speaker 1", "Speaker 2") if stereo else (tuple(f"Speaker {n}" for n in range(1, 17)) + ("Unknown speaker",) if diarization else ("Speaker 1",))
    for w in words:
        if not isinstance(w, dict) or set(w) != {"speaker", "start", "end", "word"}:
            raise ValueError("invalid ASR word")
        speaker, start, end, text = w["speaker"], w["start"], w["end"], w["word"]
        if speaker not in allowed:
            raise ValueError("invalid ASR speaker")
        if (type(start) not in (int, float) or type(end) not in (int, float) or
                not 0 <= start <= end <= duration):
            raise ValueError("invalid ASR timestamp")
        if not isinstance(text, str) or not text.strip() or len(text) > 4096 or "\ufffd" in text:
            raise ValueError("invalid ASR word text")
        if (previous is not None and (start, speaker) < previous) or start < last.get(speaker, 0) - .002:
            raise ValueError("unordered ASR timestamps")
        previous = (start, speaker)
        last[speaker] = end
    if partial:
        gaps = payload["unclear_audio"]
        if stereo or not isinstance(gaps, list) or not 0 < len(gaps) <= MAX_UNCLEAR_AUDIO:
            raise ValueError("invalid unclear-audio intervals")
        previous_end = 0.0
        wi = 0
        for gap in gaps:
            if not isinstance(gap, dict) or set(gap) != {"start", "end"}:
                raise ValueError("invalid unclear-audio interval")
            a, b = gap["start"], gap["end"]
            if (type(a) not in (int, float) or type(b) not in (int, float) or
                    not previous_end <= a < b <= duration or b-a > 3.002):
                raise ValueError("invalid unclear-audio bounds")
            while wi < len(words) and words[wi]["end"] <= a+.002:
                wi += 1
            if wi < len(words) and words[wi]["start"] < b-.002:
                raise ValueError("unclear audio overlaps trusted words")
            previous_end = b
    return stereo, words
