"""Actual app-only image + offline inference, with only DB/storage mocked."""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from datetime import datetime, timezone
import importlib.util
import os
import json
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path
import shutil
import tempfile
import uuid
import wave
from unittest.mock import patch

from callsight import worker
from callsight.config import Settings
from callsight.models import Transcript

assert all(importlib.util.find_spec(m) is None for m in (
    "av", "faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "numpy"))
def probe_api():
    """Exercise the compiled app on loopback; no database or Internet."""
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
                time.sleep(.25)
        else:
            raise RuntimeError("app-only API not healthy")
        with urllib.request.urlopen(origin + "/", timeout=3) as response:
            html = response.read().decode()
        for ext in ("js", "css"):
            paths = re.findall(r"/assets/[^\s\x22\x27]+\." + ext, html)
            assert paths
            for path in paths:
                with urllib.request.urlopen(origin + path, timeout=3) as response:
                    assert response.read(1)
        try:
            urllib.request.urlopen(origin + "/v1/calls", timeout=3)
        except urllib.error.HTTPError as exc:
            assert exc.code == 401
        else:
            raise AssertionError("private calls exposed")
        print("app-only API health, built JS/CSS, and signed-out 401 passed")
    finally:
        server.terminate()
        server.wait(timeout=8)


probe_api()
settings = Settings(asr_provider="direct_ct2", direct_ct2_socket="/socket/asr.sock")
asr = worker.create_worker_asr(settings)
samples = Path("/sample")
with tempfile.TemporaryDirectory() as temp:
    private = Path(temp)
    invalid = private / "invalid.wav"
    invalid.write_bytes(b"not a recording")
    silent = private / "silent.wav"
    with wave.open(str(silent), "wb") as writer:
        writer.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        writer.writeframes(bytes(32000))
    for sample, expected in ((invalid, "rejected"), (silent, "no speech"), (samples/"jfk.flac", "rejected")):
        try:
            asr.transcribe(str(sample), "fixture")
            raise AssertionError("invalid/ambiguous recording accepted")
        except ValueError as exc:
            assert expected in str(exc), str(exc)

# Real queue-worker entry point through analysis/report persistence, but no real DB/storage.
job = {"id": uuid.UUID("00000000-0000-4000-8000-000000000001"),
       "claimed_at": datetime(2026, 12, 24, tzinfo=timezone.utc),
       "recording_key": "synthetic/recording.wav", "external_id": "fixture-public-110",
       "org_id": "synthetic-org", "source": "upload"}
with ExitStack() as stack:
    stack.enter_context(patch.object(worker.store, "connect", side_effect=lambda _: nullcontext(object())))
    stack.enter_context(patch.object(worker.store, "claim_job", return_value=job))
    stack.enter_context(patch.object(worker.store, "renew_job", return_value=True))
    stack.enter_context(patch.object(worker.recordings, "download",
                                    side_effect=lambda _settings, _key, path: shutil.copyfile(samples/"110s.wav", path)))
    stack.enter_context(patch.object(worker.store, "org_competitors", return_value=[]))
    stack.enter_context(patch.object(worker.store, "call_deal_stage", return_value=None))
    stack.enter_context(patch.object(worker.auth, "settings_for_org", return_value=settings))
    complete = stack.enter_context(patch.object(worker.store, "complete_job", return_value=True))
    failed = stack.enter_context(patch.object(worker.store, "fail_job"))
    assert worker.process_one(settings, asr)
    failed.assert_not_called()
    complete.assert_called_once()
    _, call_id, claim, transcript, report, _ = complete.call_args.args
    assert call_id == job["id"] and claim == job["claimed_at"]
    assert isinstance(transcript, Transcript) and transcript.call_id == job["external_id"]
    assert not transcript.stereo and transcript.speakers == ["Speaker 1"]
    assert sum(len(segment.text.split()) for segment in transcript.segments) > 150
    assert report.call_id == transcript.call_id and report.speakers == ["Speaker 1"]
    assert all(0 <= segment.start_s <= 110 for segment in transcript.segments)
    assert [s.id for s in transcript.segments] == list(range(len(transcript.segments)))
    print("real queue worker + isolated public 110-second transcription + analysis + mocked persistence:", len(transcript.segments), "turns")

# Optional earlier synthetic fixtures, used only in local reproducibility runs.
if os.environ.get("REPLAYCUE_SYNTHETIC_FIXTURES"):
    root = Path(os.environ["REPLAYCUE_SYNTHETIC_FIXTURES"])
    for filename in ("stereo.wav","zoom-video.mp4","meeting-aac.m4a","phone.mp3","lossless.flac","meet-opus.webm","ogg-opus.ogg"):
        result = asr.transcribe(str(root/filename), filename)
        assert result.segments
        assert result.stereo == (filename in {"stereo.wav","meeting-aac.m4a","lossless.flac"}), filename
        if result.stereo:
            assert set(result.speakers) == {"Speaker 1","Speaker 2"}
        print(filename, result.stereo, result.speakers, len(result.segments))
