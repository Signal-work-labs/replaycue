"""Single-request local inference sidecar, not a public HTTP service."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import signal
import socketserver
import stat
import subprocess
import tempfile
import time

from callsight import asr_wire as wire
from direct import Engine, transcribe_result


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        conn = self.request
        result = {"version": 1, "error": "unavailable"}
        try:
            deadline = time.monotonic() + 60
            magic, fmt, length = wire.HEADER.unpack(wire.read_exact(conn, wire.HEADER.size, deadline))
            if magic != wire.MAGIC or fmt not in wire.FORMATS or not 0 < length <= wire.MAX_UPLOAD:
                raise ValueError("invalid recording frame")
            with tempfile.TemporaryDirectory(prefix="sidecar-") as work:
                source = Path(work) / ("recording" + wire.FORMATS[fmt])
                with source.open("xb") as recording:
                    remaining = length
                    while remaining:
                        size = min(wire.BLOCK, remaining)
                        recording.write(wire.read_exact(conn, size, deadline))
                        remaining -= size
                wire.require_eof(conn, deadline)
                result = transcribe_result(source, self.server.decoder, self.server.engine)
                wire.validate_result(result)
        except (ValueError, subprocess.CalledProcessError) as exc:
            # Expose only a stable error; never native decoder output, paths, or input content.
            result = {"version": 1, "error": "no_speech" if isinstance(exc, ValueError) and str(exc) == "no speech" else "invalid_recording"}
        except Exception:
            result = {"version": 1, "error": "unavailable"}
        try:
            wire.send_json(conn, result, time.monotonic() + 30)
        except (ValueError, OSError):
            pass


class Server(socketserver.UnixStreamServer):
    request_queue_size = 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("socket", "decoder", "model", "vad"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if not args.socket.is_absolute() or len(os.fsencode(args.socket)) > 100:
        raise ValueError("invalid sidecar socket path")
    # Operator provisions a dedicated, private group-accessible socket directory.
    parent = args.socket.parent
    if parent.is_symlink() or not parent.is_dir() or parent.stat().st_mode & stat.S_IWOTH:
        raise ValueError("unsafe sidecar socket directory")
    if os.path.lexists(args.socket):
        raise ValueError("socket already exists; operator must inspect stale endpoint")
    os.umask(0o077)
    engine = Engine(args.model, args.vad)  # English-only deliberately; multilingual quality blocked.
    server = Server(str(args.socket), Handler)
    identity = args.socket.lstat()
    try:
        os.chmod(args.socket, 0o660)
        server.engine, server.decoder = engine, args.decoder
        def stop(signum, frame):
            raise SystemExit(0)
        signal.signal(signal.SIGTERM, stop)
        server.serve_forever()
    finally:
        server.server_close()
        try:
            current = args.socket.lstat()
            if stat.S_ISSOCK(current.st_mode) and (current.st_dev,current.st_ino) == (identity.st_dev,identity.st_ino):
                args.socket.unlink()
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    main()
