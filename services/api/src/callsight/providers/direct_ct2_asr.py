"""Explicitly experimental isolated provider; no PyAV/FFmpeg imports."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import stat
import time

from .. import asr_wire as wire
from ..models import AudioGap, Segment, Transcript
from ..registry import register
from .whisper_asr import merge_channels, split_on_pauses


@register("asr", "direct_ct2")
class DirectCT2ASR:
    name = "direct_ct2"
    _magic = wire.MAGIC
    _max_upload = wire.MAX_UPLOAD
    _max_duration = wire.MAX_DURATION
    _deadline_s = 900
    _diarized = False
    _allow_partial = False

    def __init__(self, *, socket_path: str, diarization: str = "", **_: object):
        if diarization != ("sherpa" if self._diarized else ""):
            raise ValueError("isolated ASR diarization mode does not match provider")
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
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= self._max_upload:
                raise ValueError("recording outside isolated ASR upload limit")
            deadline = time.monotonic() + self._deadline_s
            try:
                if not stat.S_ISSOCK(os.lstat(self.socket_path).st_mode):
                    raise ValueError("configured ASR path is not a Unix socket")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                    conn.settimeout(10)
                    conn.connect(self.socket_path)
                    wire.send(conn, wire.HEADER.pack(self._magic, fmt, info.st_size), deadline)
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
        stereo, words = wire.validate_result(result, max_duration=self._max_duration, diarization=self._diarized,
                                             allow_partial=self._allow_partial)
        if self._diarized and not stereo:
            # Preserve changes of anonymous speaker even across very short
            # pauses. Unknown words remain in the transcript, not reassigned.
            turns = []
            last_end = None
            for w in words:
                if (not turns or turns[-1][1] != w["speaker"] or w["start"] - last_end >= 1.0
                        or w["start"] - turns[-1][0] >= 20.0):
                    turns.append((w["start"], w["speaker"], []))
                turns[-1][2].append(w["word"])
                last_end = w["end"]
            segments = [Segment(i, round(start, 2), speaker, "".join(parts).strip())
                        for i, (start, speaker, parts) in enumerate(turns)]
            return Transcript(call_id=call_id, segments=segments, stereo=False,
                              media_duration_s=float(result["duration_seconds"]))
        gaps = [AudioGap(g["start"], g["end"]) for g in result.get("unclear_audio", [])]
        if gaps:
            # Do not merge a transcript turn across an explicit uncertain interval.
            parts = [[]]
            index = 0
            for w in words:
                while index < len(gaps) and w["start"] >= gaps[index].end_s-.002:
                    parts.append([])
                    index += 1
                parts[-1].append((w["start"], w["end"], w["word"]))
            turns = [turn for part in parts for turn in split_on_pauses(part, max_turn_s=20.0)]
            segments = merge_channels([("Speaker 1", turns)])
            return Transcript(call_id=call_id, segments=segments, stereo=False,
                              media_duration_s=float(result["duration_seconds"]), unclear_audio=gaps)
        channels = {"Speaker 1": [], "Speaker 2": []}
        for w in words:
            channels[w["speaker"]].append((w["start"], w["end"], w["word"]))
        segments = merge_channels((speaker, split_on_pauses(parts, max_turn_s=20.0)) for speaker, parts in channels.items())
        if not segments:
            raise ValueError("no speech found in the recording")
        return Transcript(call_id=call_id, segments=segments, stereo=stereo,
                          media_duration_s=float(result["duration_seconds"]))


@register("asr", "native_ct2_long")
class NativeLongASR(DirectCT2ASR):
    """Explicit long-protocol qualification; no fallback to short/legacy."""
    name = "native_ct2_long"
    _magic = wire.LONG_MAGIC
    _max_upload = wire.LONG_MAX_UPLOAD
    _max_duration = wire.LONG_MAX_DURATION
    # Leaves margin under the current two-hour database claim expiry.
    # A production multi-hour job still needs independently validated leasing.
    _deadline_s = 5400


@register("asr", "native_ct2_full")
class NativeFullASR(DirectCT2ASR):
    """Eight-hour qualification protocol; normalized disk spool, renewable DB lease."""
    name = "native_ct2_full"
    _allow_partial = True
    _magic = wire.FULL_MAGIC
    _max_upload = wire.LONG_MAX_UPLOAD
    _max_duration = wire.FULL_MAX_DURATION
    _deadline_s = 6 * 3600


@register("asr", "native_ct2_diarized")
class NativeDiarizedASR(NativeFullASR):
    """Explicit RCASR004 qualification only; never downgrade to V3."""
    name = "native_ct2_diarized"
    _magic = wire.DIARIZED_MAGIC
    _diarized = True
    _allow_partial = False
