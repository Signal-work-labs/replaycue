"""Optional CI maximum-budget regression for trusted synthetic silence only."""
from pathlib import Path
import argparse
import json
import resource
import time
import wave

from direct import Engine, MAX_RECORDING_SECONDS, transcribe


def main():
    parser = argparse.ArgumentParser()
    for flag in ("source", "decoder", "model", "vad"):
        parser.add_argument("--"+flag, type=Path, required=True)
    args = parser.parse_args()
    with wave.open(str(args.source), "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getnframes()) != (
                2, 2, 48000, 48000*MAX_RECORDING_SECONDS):
            raise ValueError("unexpected maximum-budget fixture")
    started = time.monotonic()
    engine = Engine(args.model, args.vad)
    try:
        transcribe(args.source, args.decoder, engine)
    except ValueError as exc:
        if str(exc) != "no speech":
            raise
    else:
        raise AssertionError("maximum-budget silence produced transcript")
    result = {
        "duration_seconds": MAX_RECORDING_SECONDS,
        "wall_seconds": round(time.monotonic()-started, 3),
        "self_peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    peak = Path("/sys/fs/cgroup/memory.peak")
    if peak.is_file():
        result["cgroup_peak_bytes"] = int(peak.read_text())
    print(json.dumps(result))


if __name__ == "__main__":
    main()
