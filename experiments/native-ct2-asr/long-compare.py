"""RCASR002 qualification with actual pinned public speech; no real customer data."""
from collections import Counter
import os
import wave
from pathlib import Path
import socket
import time

from callsight import asr_wire as wire
from callsight.config import Settings
from callsight.providers.asr_selection import create_worker_asr

SOCKET = "/socket/asr.sock"
ROOT = Path("/sample")


def exchange(path=None, *, magic=wire.LONG_MAGIC, size=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(5400)
        conn.connect(SOCKET)
        length = size if size is not None else path.stat().st_size
        conn.sendall(wire.HEADER.pack(magic, b"WAV ", length))
        if path is not None:
            with path.open("rb") as stream:
                while chunk := stream.read(wire.BLOCK):
                    conn.sendall(chunk)
        conn.shutdown(socket.SHUT_WR)
        return wire.receive_json(conn, time.monotonic()+5400)


for kwargs in ({"magic": wire.MAGIC, "size": 1},
               {"size": wire.LONG_MAX_UPLOAD+1}, {"size": 0}, {"size": 9}):
    try:
        assert exchange(**kwargs) == {"version": 1, "error": "invalid_recording"}
    except (ConnectionResetError, BrokenPipeError):
        pass  # immediate rejection; no partial transcript returned
print("V2 rejects V1, oversize, empty and truncated requests")

# The extended resampler and engine must match the already qualified short
# input at comparable quality; use the identical pinned excerpt.
short = exchange(ROOT/"110s.wav")
wire.validate_result(short, max_duration=wire.LONG_MAX_DURATION)
assert short["duration_seconds"] == 110 and not short["stereo"]
assert len(short["words"]) > 300
extended = exchange(ROOT/"660s.wav")
wire.validate_result(extended, max_duration=wire.LONG_MAX_DURATION)
assert extended["duration_seconds"] == 660 and not extended["stereo"]
counts = Counter(min(5, int(w["start"]//110)) for w in extended["words"])
assert len(counts) == 6 and all(300 < count < 360 for count in counts.values()), counts
assert extended["words"][-1]["end"] > 655
print("V2 continuous 660-second speech preserved all six intervals:", dict(counts))

# This upload is larger than the old encoded limit and contains a long quiet
# gap followed by real late speech. Exercise the actual app provider, not just
# the native CLI, to detect truncation or timestamp resets.
source = ROOT/"990s-gap.wav"
assert wire.MAX_UPLOAD < source.stat().st_size < wire.LONG_MAX_UPLOAD
asr = create_worker_asr(Settings(asr_provider="native_ct2_long", direct_ct2_socket=SOCKET))
# The real JFK FLAC is two nearly identical channels of the same speech.
# V2 must transcribe it once, never falsely assign a second speaker.
jfk = asr.transcribe(str(ROOT/"jfk.flac"), "dual-mono-public-speech")
assert abs(jfk.duration_s-11) < .001 and not jfk.stereo
assert {s.speaker for s in jfk.segments} == {"Speaker 1"}
assert "country" in " ".join(s.text for s in jfk.segments).lower()
print("V2 real stereo FLAC correctly downmixed to a single logical speaker")
distinct = asr.transcribe(str(ROOT/"distinct-stereo.wav"), "distinct-public-stereo")
assert distinct.stereo and {s.speaker for s in distinct.segments} == {"Speaker 1", "Speaker 2"}
assert abs(distinct.duration_s-40) < .001
assert max(s.start_s for s in distinct.segments if s.speaker=="Speaker 2") >= 20
try:
    asr.transcribe(str(ROOT/"ambiguous-stereo.wav"), "ambiguous-public-stereo")
except ValueError as exc:
    assert "recording rejected" in str(exc)
else:
    raise AssertionError("ambiguous partially independent stereo was accepted")
print("V2 distinct stereo preserved both speakers; ambiguous stereo rejected")
transcript = asr.transcribe(str(source), "public-long-recording")
assert transcript.duration_s == 990 and not transcript.stereo
early = sum(len(s.text.split()) for s in transcript.segments if s.start_s < 110)
late = sum(len(s.text.split()) for s in transcript.segments if s.start_s >= 880)
assert early > 300 and late > 300, (early, late)
assert not any(120 < s.start_s < 875 for s in transcript.segments)
assert transcript.segments[-1].start_s > 970
print(f"V2 real app provider: {source.stat().st_size} bytes, 990 seconds, early {early}, late {late} words")

if os.getenv("FULL_LIMIT") == "true":
    source = ROOT/"500mib.wav"
    assert source.stat().st_size == wire.LONG_MAX_UPLOAD
    with wave.open(str(source), "rb") as wav:
        duration = wav.getnframes()/wav.getframerate()
    result = asr.transcribe(str(source), "public-exact-upload-boundary")
    assert abs(result.duration_s-duration) < .001 and 3600 < duration < wire.LONG_MAX_DURATION
    early = sum(len(s.text.split()) for s in result.segments if s.start_s < 110)
    late = sum(len(s.text.split()) for s in result.segments if s.start_s >= duration-111)
    assert early > 300 and late > 300, (early, late)
    assert not any(120 < s.start_s < duration-120 for s in result.segments)
    print(f"V2 exact 500 MiB upload passed {duration:.2f}s, early {early}, late {late} words")
