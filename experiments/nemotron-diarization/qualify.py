"""Research-only, hash-pinned four-meeting qualification of native Nemotron.
No production audio, transcript or recording is committed or emitted.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import subprocess
import time
import wave
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SCORE = runpy.run_path(str(ROOT / "native-ct2-asr/conversation-quality.py"))["diarization_score"]
DURATION = 360
MAX_DER, MAX_OVERLAP_DER = .20, .40
MODEL_COMMIT = "f667ed73aee57d40cc39428eb768b4fd87a0a29e"
MODEL_SHA = "08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1"
MODEL = "Nemotron-3-Diarization.q8_0.gguf"
AMI_REVISION = "722d8891643e1e4dc62cfd0d198fa05a1646c3cc"
ANNOTATION_SHA = "b56e5babb2496b8795deeeda7e71178d7fbc9963f94276cf2a3f4b56ebbc9f9d"
FIXTURES = (
    ("screening", "EN2002a", "a15017d0d3c871866971ee178052a0ce3a7e44d6fbf89fc23dcab326511b65f5",
     "b29aea20df9425293b0a26b71c5d7cc4c6ba5d65f038d84f97e25a899583a172", 110),
    ("held_out", "ES2004a", "3e2560b19bee6952c7c7ce041b0f1ea8a7ea9468044c4eea79d2a2c67e24ab0f",
     "f2f42057242935217b64907834a90cf1dfc5d98e6142605573fc298715eeed64", 63),
    ("held_out_is", "IS1009a", "6eb5a0ede0d9e72794f976ce7bea5b78133eae969f99b4c5418b43c2468d25b1",
     "00b03197168d3da62736dba8f535de3a2314f51d3638848c5407534584e9503a", 79),
    ("held_out_ts", "TS3003a", "b6ce59ff735c234afdd94b13744aa26f6785af746170543fd03b33160e920a6d",
     "2f5b6520da83f11a3c3cbe43a45e0bc36e255d928a01d12702f4b3ee45d1d55b", 43),
)
# Locked on the screening clip before the held-out run. Never tune on held-out.
SETTINGS = ("--preset", "v3-offline", "--onset", "0.20", "--offset", "0.15",
            "--pad-onset", "0.20", "--pad-offset", "0.20",
            "--min-duration-on", "0.10", "--min-duration-off", "0.45")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(url, path, digest):
    if not path.exists():
        part = path.with_suffix(path.suffix + ".part")
        if part.exists():
            raise ValueError("prior partial download; use a new scratch directory")
        subprocess.run(["curl", "-fLSs", "--retry", "5", "--retry-delay", "3",
                        "--max-time", "600", url, "-o", str(part)], check=True)
        if sha(part) != digest:
            raise ValueError("download digest mismatch")
        part.rename(path)
    if path.is_symlink() or sha(path) != digest:
        raise ValueError("artifact digest mismatch")
    return path


def references(annotation, meeting, expected):
    refs = []
    with zipfile.ZipFile(annotation) as z:
        for speaker in "ABCD":
            for entry in ET.fromstring(z.read(f"segments/{meeting}.{speaker}.segments.xml")):
                a, b = float(entry.attrib["transcriber_start"]), float(entry.attrib["transcriber_end"])
                if 0 <= a < DURATION and b > a:
                    refs.append((a, min(b, DURATION), speaker))
    if len(refs) != expected or len({s for _, _, s in refs}) != 4:
        raise ValueError("reference drift")
    return refs


def clip_fixture(assets, fixture):
    name, meeting, digest, clip_digest, expected = fixture
    src = fetch(f"https://huggingface.co/datasets/FluidInference/ami-corpus-mirror/resolve/{AMI_REVISION}/sdm/{meeting}.Mix-Headset.wav",
                assets / f"{name}-source.wav", digest)
    clip = assets / f"{name}.wav"
    if not clip.exists():
        with wave.open(str(src)) as f, wave.open(str(clip), "wb") as w:
            if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, 16000) or f.getnframes() < DURATION * 16000:
                raise ValueError("unexpected fixture encoding")
            w.setparams(f.getparams())
            w.writeframes(f.readframes(DURATION * 16000))
    if clip.is_symlink() or sha(clip) != clip_digest:
        raise ValueError("fixture slice digest mismatch")
    annotation = fetch("https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip",
                       assets / "ami-annotations.zip", ANNOTATION_SHA)
    return clip, references(annotation, meeting, expected)


def parse_rttm(lines, recording):
    segments = []
    labels = {}
    for line in lines:
        fields = line.split()
        if len(fields) != 10 or fields[:2] != ["SPEAKER", recording] or fields[2] != "1":
            raise ValueError("invalid RTTM record")
        start, length = float(fields[3]), float(fields[4])
        end = start + length
        if not all(map(math.isfinite, (start, length, end))) or start < 0 or length <= 0 or end > DURATION + .02:
            raise ValueError("invalid RTTM bounds")
        label = labels.setdefault(fields[7], len(labels) + 1)
        if label > 8 or len(segments) >= 100000:
            raise ValueError("invalid RTTM speaker or segment count")
        if min(end, DURATION) > start:
            segments.append((start, min(end, DURATION), label))
    if not segments:
        raise ValueError("empty diarization output")
    return segments


def qualifies(result):
    overall, overlap = result["overall"]["der"], result["overlap"]["der"]
    return (overall is not None and overlap is not None and overall <= MAX_DER
            and overlap <= MAX_OVERLAP_DER and result["predicted_known_speakers"] == result["reference_speakers"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", required=True, type=lambda p: Path(p).resolve())
    parser.add_argument("--assets", required=True, type=lambda p: Path(p).resolve())
    parser.add_argument("--report", required=True, type=lambda p: Path(p).resolve())
    args = parser.parse_args()
    args.assets.mkdir(parents=True, exist_ok=True)
    if args.report.exists():
        raise ValueError("report already exists; preserve the earlier evidence")
    model = fetch(f"https://huggingface.co/nvidia/Nemotron-3-Diarization/resolve/{MODEL_COMMIT}/{MODEL}",
                  args.assets / MODEL, MODEL_SHA)
    out = {}
    for fixture in FIXTURES:
        name = fixture[0]
        clip, refs = clip_fixture(args.assets, fixture)
        rttm = args.assets / f"{name}.rttm"
        if rttm.exists():
            raise ValueError("prior RTTM exists; use fresh scratch")
        begin = time.monotonic()
        subprocess.run([str(args.bin), "diarize", str(clip), "--model", str(model), "--device", "cpu",
                        "--format", "rttm", "--recording-id", name, "--output", str(rttm), *SETTINGS],
                       check=True, timeout=1800, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env={"PATH": os.defpath, "HOME": str(args.assets), "OMP_NUM_THREADS": "2",
                            "VECLIB_MAXIMUM_THREADS": "2"})
        if rttm.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("oversized diarization output")
        result = SCORE(refs, parse_rttm(rttm.read_text().splitlines(), name), DURATION)
        result["elapsed_seconds"] = round(time.monotonic() - begin, 2)
        result["acceptance_passed"] = qualifies(result)
        out[name] = result
        print(json.dumps({name: result}), flush=True)
    report = {"maximum_der": MAX_DER, "maximum_overlap_der": MAX_OVERLAP_DER,
              "model_revision": MODEL_COMMIT, "model_sha256": MODEL_SHA,
              "settings": SETTINGS, "meetings": out,
              "acceptance_passed": all(r["acceptance_passed"] for r in out.values()),
              "release_qualified": False}
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    return 0 if report["acceptance_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
