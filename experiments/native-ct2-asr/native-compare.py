"""Exercise real socket frames and compare the native English runtime to #84."""
import json
from pathlib import Path
import socket
import time

from callsight import asr_wire as wire

SOCKET = "/socket/asr.sock"
def exchange(header, body=b""):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(900)
        conn.connect(SOCKET)
        conn.sendall(header)
        conn.sendall(body)
        conn.shutdown(socket.SHUT_WR)
        return wire.receive_json(conn, time.monotonic() + 900)

def header(fmt, count):
    return wire.HEADER.pack(wire.MAGIC, fmt, count)

for h, body in [
    (b"broken", b""),
    (header(b"BAD ", 1), b"x"),
    (header(b"WAV ", 0), b""),
    (header(b"WAV ", wire.MAX_UPLOAD+1), b""),
    (header(b"WAV ", 5), b"x"),
    (header(b"WAV ", 1), b"xy"),
]:
    try:
        result = exchange(h, body)
        assert result == {"version": 1, "error": "invalid_recording"}
    except (ConnectionResetError, BrokenPipeError):
        # Malformed clients may send unread bytes after an invalid header.
        # Closing the connection immediately is also a fail-closed rejection.
        # Do not relax receive_json or any checks on valid uploads.
        pass
print("Malformed, oversized, truncated and trailing frames rejected")

sample = Path("/sample/110s.wav").read_bytes()
actual = exchange(header(b"WAV ", len(sample)), sample)
wire.validate_result(actual)
expected = json.loads(Path("/sample/reference.json").read_text())
wire.validate_result(expected)
a, b = expected["words"], actual["words"]
assert actual["duration_seconds"] == expected["duration_seconds"] == 110
assert not actual["stereo"] and not expected["stereo"]
assert len(a) == len(b) and len(a) > 150
matches = sum(x["word"] == y["word"] for x, y in zip(a, b, strict=True))
delta = max(abs(x[k]-y[k]) for x,y in zip(a,b,strict=True) for k in ("start","end"))
print(f"Reference parity: {matches}/{len(a)} exact words, max timestamp offset {delta:.3f}s")
# Different numerical backends can change some decoding choices. Treat this as
# one-fixture regression evidence, not human ground truth or general ASR quality.
assert matches / len(a) >= .98 and delta <= .30

# Use the existing test-only 600-second stereo silence at 16 kHz. This fits the
# encoded request bound and exercises both native VAD tracks and cleanup.
long_sample = Path("/sample/600s.wav").read_bytes()
start = time.monotonic()
assert len(long_sample) < wire.MAX_UPLOAD
result = exchange(header(b"WAV ", len(long_sample)), long_sample)
assert result == {"version": 1, "error": "no_speech"}
print(f"600-second stereo silence rejected as no speech in {time.monotonic()-start:.2f}s")
