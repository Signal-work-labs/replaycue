"""Inspect/build ReplayCue release artifacts without modifying running services."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

IMAGE = re.compile(r"sha256:[0-9a-f]{64}\Z")
REV = re.compile(r"[0-9a-f]{40}\Z")
REV_LABEL = "org.opencontainers.image.revision"
PROBE = r"""
import hashlib, importlib.resources, json, os, re, shutil
import urllib.error, urllib.request, subprocess, sys, time
from pathlib import Path
from callsight import api, worker
assert os.geteuid() != 0, "container must not run as root"
mode = sys.argv[1]
candidate = sys.argv[2] == "candidate"
if candidate:
    assert (os.geteuid(), os.getegid()) == (1000, 1000), "appuser cache ownership changed"
    assert Path.home() == Path("/home/appuser") and Path.cwd() == Path("/app")
    assert sys.version_info[:2] == (3, 12) and sys.prefix == "/opt/venv"
    assert os.confstr("CS_GNU_LIBC_VERSION").startswith("glibc ")
    subprocess.run([sys.executable, "-m", "pip", "check"], check=True, stdout=sys.stderr)
paths = importlib.resources.files("callsight.migrations")
migrations = {p.name[:-4]: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in paths.iterdir() if p.name.endswith(".sql")}
assert migrations, "no bundled migrations"
if mode == "native-worker":
    import importlib.util
    from callsight.config import Settings
    from callsight.providers.asr_selection import create_worker_asr
    assert os.access(Path.home() / ".cache", os.W_OK)
    assert all(importlib.util.find_spec(m) is None for m in
               ("av", "faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "numpy"))
    assert create_worker_asr(Settings(asr_provider="direct_ct2", direct_ct2_socket="/socket/asr.sock")).name == "direct_ct2"
    assert create_worker_asr(Settings(asr_provider="native_ct2_long", direct_ct2_socket="/socket/asr.sock")).name == "native_ct2_long"
    assert create_worker_asr(Settings(asr_provider="native_ct2_full", direct_ct2_socket="/socket/asr.sock")).name == "native_ct2_full"
if mode == "worker":
    assert os.access(Path.home() / ".cache", os.W_OK), "cache directory is not writable"
    import faster_whisper
    assert shutil.which("python")
if mode == "worker" and candidate:
    import struct, tempfile, wave
    import av
    import numpy as np
    from callsight.providers.whisper_asr import WhisperASR, decode_recording
    # Check the real audio decoder without network access or downloading a model.
    assert tuple(map(int, av.__version__.split(".")[:2])) >= (19, 1), av.__version__
    ffmpeg_version = re.match(r"^(\d+)\.(\d+)(?:[.\-+]|$)", av.ffmpeg_version_info)
    assert ffmpeg_version and tuple(map(int, ffmpeg_version.groups())) >= (9, 1), av.ffmpeg_version_info
    with tempfile.TemporaryDirectory() as temp:
        for channels in (1, 2):
            path = str(Path(temp) / f"test-{channels}.wav")
            signal = (8192, -4096)[:channels]
            with wave.open(path, "wb") as audio:
                audio.setnchannels(channels)
                audio.setsampwidth(2)
                audio.setframerate(8000)
                audio.writeframes(struct.pack("<" + "h" * channels, *signal) * 4000)
            stereo, decoded = decode_recording(path)
            assert stereo == (channels == 2) and len(decoded) == channels
            for samples, expected in zip(decoded, signal):
                assert samples.shape == (8000,) and samples.dtype == np.float32
                assert samples.flags.c_contiguous
                assert np.allclose(samples[100:-100], expected / 32768, atol=0.005)
            # Transcription entrypoint must hand numeric arrays to Whisper, not a file.
            asr = object.__new__(WhisperASR)
            asr._diarizer = None
            def fake_transcribe(samples):
                assert samples.shape == (8000,) and samples.dtype == np.float32
                return [(0.0, "test speech")]
            asr._transcribe = fake_transcribe
            transcript = asr.transcribe(path, "smoke")
            assert transcript.stereo == stereo and len(transcript.segments) == channels
if mode == "api":
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "callsight.api:app",
                               "--host", "127.0.0.1", "--port", "8000"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        origin = "http://127.0.0.1:8000"
        for _ in range(40):
            try:
                with urllib.request.urlopen(origin + "/health", timeout=1) as response:
                    assert json.load(response)["status"] == "ok"
                break
            except OSError:
                if server.poll() is not None:
                    raise
                time.sleep(0.25)
        else:
            raise RuntimeError("API did not become healthy")
        with urllib.request.urlopen(origin + "/", timeout=3) as response:
            html = response.read().decode()
        for ext in ("js", "css"):
            urls = re.findall(r'["\x27](/assets/[^"\x27]+\.' + ext + r')["\x27]', html)
            assert urls, f"entry page has no built {ext}"
            for url in urls:
                with urllib.request.urlopen(origin + url, timeout=3) as response:
                    assert response.read(1), f"empty {url}"
        try:
            urllib.request.urlopen(origin + "/v1/calls", timeout=3)
        except urllib.error.HTTPError as e:
            assert e.code == 401
        else:
            raise RuntimeError("private calls endpoint did not reject signed-out access")
    finally:
        server.terminate()
        server.wait(timeout=8)
print(json.dumps(migrations))
"""


def command(*args, timeout=40):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()


def inspect_image(image, mode, *, candidate=False):
    if not IMAGE.fullmatch(image):
        raise ValueError("image must be a complete local sha256 ID, not a tag")
    item, = json.loads(command("docker", "image", "inspect", image))
    if item["Id"] != image:
        raise ValueError("local image ID did not match")
    raw = command("docker", "run", "--rm", "--pull=never", "--network=none",
                  "--entrypoint", "python", image, "-c", PROBE, mode, "candidate" if candidate else "baseline")
    return {"image": image, "revision": (item["Config"].get("Labels") or {}).get(REV_LABEL),
            "migrations": json.loads(raw)}


def pair(api, worker, revision=None):
    # Rollback targets can predate the current dependency/base image. Check their
    # health and migration identity without requiring the new candidate's decoder.
    api = inspect_image(api, "api", candidate=revision is not None)
    worker = inspect_image(worker, "worker", candidate=revision is not None)
    if revision and (api["revision"] != revision or worker["revision"] != revision):
        raise ValueError("candidate image revision labels do not match the selected commit")
    if api["migrations"] != worker["migrations"]:
        raise ValueError("API and worker do not bundle identical migrations")
    return {"api": api["image"], "worker": worker["image"], "revision": revision, "migrations": api["migrations"]}


def build(revision):
    if not REV.fullmatch(revision) or command("git", "rev-parse", revision + "^{commit}") != revision:
        raise ValueError("a full locally available commit SHA is required")
    with tempfile.TemporaryDirectory(prefix="replaycue-release-") as tmp:
        archive = Path(tmp) / "source.tar"
        context = Path(tmp) / "build"
        context.mkdir()
        subprocess.run(["git", "archive", "-o", str(archive), revision], check=True)
        subprocess.run(["tar", "-xf", str(archive), "-C", str(context)], check=True, stdout=sys.stderr)
        iid = Path(tmp) / "iid"
        subprocess.run(["docker", "build", "--iidfile", str(iid), "--label", f"{REV_LABEL}={revision}",
                        "-f", str(context / "services/api/Dockerfile"), str(context)], check=True, stdout=sys.stderr)
        return iid.read_text().strip()


def rollback(previous, candidate, applied):
    if previous["migrations"] != candidate["migrations"]:
        raise ValueError("migration files differ; automatic exact-image rollback is unsafe")
    if (not isinstance(applied, list) or any(not isinstance(version, str) for version in applied)
            or len(set(applied)) != len(applied) or set(applied) != set(previous["migrations"])):
        raise ValueError("live DB migration versions do not match the known-good image set")
    return override(previous)


def override(pair):
    return {"services": {role: {"image": pair[role], "pull_policy": "never"} for role in ("api", "worker")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    preflight = sub.add_parser("preflight")
    preflight.add_argument("revision")
    preflight.add_argument("--api")
    preflight.add_argument("--worker")
    preflight.add_argument("--override", action="store_true")
    preflight.add_argument("--native", help="exact local native ASR image ID")
    plan = sub.add_parser("rollback")
    for name in ("previous-api", "previous-worker", "candidate-api", "candidate-worker", "applied"):
        plan.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        if args.action == "preflight":
            if not REV.fullmatch(args.revision) or bool(args.api) != bool(args.worker):
                parser.error("provide the full revision and either both exact image IDs or neither")
            if not args.native or not args.api or args.api != args.worker or args.override:
                parser.error("native release requires exact matching API/worker IDs and --native; legacy two-role rollout is unsafe")
            from native_release_preflight import candidate as native_candidate
            result = native_candidate(args.api, args.native, args.revision)
        else:
            previous = pair(args.previous_api, args.previous_worker)
            candidate = pair(args.candidate_api, args.candidate_worker)
            result = rollback(previous, candidate, json.loads(Path(args.applied).read_text()))
    except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
        parser.exit(1, f"Preflight refused: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
