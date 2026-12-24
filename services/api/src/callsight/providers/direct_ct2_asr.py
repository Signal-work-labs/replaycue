"""Explicitly experimental isolated provider; no PyAV/FFmpeg imports."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import stat
import time

from .. import asr_wire as wire
from ..models import Transcript
from ..registry import register
from .whisper_asr import merge_channels, split_on_pauses


@register("asr", "direct_ct2")
class DirectCT2ASR:
    name = "direct_ct2"

    def __init__(self, *, socket_path: str, diarization: str = "", **_: object):
        if diarization:
            raise ValueError("isolated ASR does not support mono diarization")
        if not os.path.isabs(socket_path) or len(os.fsencode(socket_path)) > 100:
            raise ValueError("isolated ASR requires a configured absolute Unix socket path")
        self.socket_path = socket_path

    def transcribe(self, source: bytes | str, call_id: str) -> Transcript:
        if not isinstance(source, str):
            raise TypeError("isolated ASR expects a file path")
        fmt = next((key for key, suffix in wire.FORMATS.items() if Path(source).suffix.lower() == suffix), None)
        if fmt is None:
            raise ValueError("unsupported recording format")
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as recording:
            info = os.fstat(recording.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= wire.MAX_UPLOAD:
                raise ValueError("recording outside isolated ASR upload limit")
            deadline = time.monotonic() + 900
            try:
                if not stat.S_ISSOCK(os.lstat(self.socket_path).st_mode):
                    raise ValueError("configured ASR path is not a Unix socket")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                    conn.settimeout(10)
                    conn.connect(self.socket_path)
                    wire.send(conn, wire.HEADER.pack(wire.MAGIC, fmt, info.st_size), deadline)
                    remaining = info.st_size
                    while remaining:
                        chunk = recording.read(min(wire.BLOCK, remaining))
                        if not chunk:
                            raise ValueError("recording changed during transfer")
                        wire.send(conn, chunk, deadline)
                        remaining -= len(chunk)
                    if recording.read(1):
                        raise ValueError("recording changed during transfer")
                    conn.shutdown(socket.SHUT_WR)
                    result = wire.receive_json(conn, deadline)
            except OSError as exc:
                raise RuntimeError("isolated ASR connection failed") from exc
        stereo, words = wire.validate_result(result)
        channels = {"Speaker 1": [], "Speaker 2": []}
        for w in words:
            channels[w["speaker"]].append((w["start"], w["end"], w["word"]))
        segments = merge_channels((speaker, split_on_pauses(parts, max_turn_s=20.0)) for speaker, parts in channels.items())
        if not segments:
            raise ValueError("no speech found in the recording")
        return Transcript(call_id=call_id, segments=segments, stereo=stereo,
                          media_duration_s=float(result["duration_seconds"]))
