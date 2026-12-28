"""Fail closed on unqualified language declarations, including direct API clients."""
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from callsight import recordings, store, worker
from callsight.api import app
from callsight.config import Settings

PROFILE = "multilingual-small/en"


@pytest.mark.parametrize("model", [PROFILE, "english/en"])
def test_fixed_english_profile(model):
    env = {"CALLSIGHT_ASR_PROVIDER": "native_ct2_full", "CALLSIGHT_NATIVE_RELEASE_PROFILE": model}
    assert Settings.from_env(env).native_release_profile == model


@pytest.mark.parametrize("profile,provider,diarization", [
    ("multilingual-small/auto", "native_ct2_full", ""),
    ("multilingual-small/hi", "native_ct2_full", ""),
    ("hindi-small/hi", "native_ct2_full", ""),
    (PROFILE, "whisper", ""),
    (PROFILE, "native_ct2_full", "pyannote"),
])
def test_refuse_unqualified_configuration(profile, provider, diarization):
    with pytest.raises(ValueError, match="fixed English"):
        Settings.from_env({"CALLSIGHT_ASR_PROVIDER": provider,
                           "CALLSIGHT_NATIVE_RELEASE_PROFILE": profile,
                           "CALLSIGHT_DIARIZATION": diarization})


@pytest.mark.parametrize("language", ["", "hi", "auto", "en-hi", "EN"])
def test_direct_api_refuses_without_declaration(monkeypatch, fake_principal, language):
    for name, value in {"CALLSIGHT_ASR_PROVIDER": "native_ct2_full",
                        "CALLSIGHT_NATIVE_RELEASE_PROFILE": PROFILE,
                        "CALLSIGHT_S3_ENDPOINT": "unused"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(recordings, "put", lambda *a, **k: pytest.fail("audio must not be stored"))
    client = TestClient(app)
    response = client.post("/v1/calls/upload", files={"file": ("sample.wav", b"RIFF")},
                               data={"recording_language": language})
    assert response.status_code == 422
    assert "English-only" in response.json()["detail"]


def test_accept_and_bind_declaration_before_queuing(monkeypatch, fake_principal):
    for name, value in {"CALLSIGHT_ASR_PROVIDER": "native_ct2_full",
                        "CALLSIGHT_NATIVE_RELEASE_PROFILE": PROFILE,
                        "CALLSIGHT_S3_ENDPOINT": "unused", "CALLSIGHT_DATABASE_URL": "unused"}.items():
        monkeypatch.setenv(name, value)
    events = []
    monkeypatch.setattr(recordings, "put", lambda *a, **k: events.append("storage"))
    monkeypatch.setattr(store, "connect", lambda *a: nullcontext("conn"))
    monkeypatch.setattr(store, "create_queued_call", lambda *a, **k: events.append(("queue", a[2])))
    monkeypatch.setattr(store, "audit", lambda *a: events.append(("audit", a[4], a[5])))
    client = TestClient(app)
    response = client.post("/v1/calls/upload", files={"file": ("sample.wav", b"RIFF")},
                               data={"recording_language": "en"})
    assert response.status_code == 202
    assert events[0] == "storage"
    assert str(events[1][1]) == response.json()["id"]
    assert events[2] == ("audit", response.json()["id"], {"source": "audio", "native_release_profile": PROFILE})


@pytest.mark.parametrize("source,declared", [("audio", False), ("zoom", True), ("zoom", False)])
def test_worker_never_fetches_or_transcribes_unqualified_recording(monkeypatch, source, declared):
    settings = Settings(database_url="fake", asr_provider="native_ct2_full", native_release_profile=PROFILE)
    ids = uuid4(), uuid4()
    job = {"id": ids[0], "org_id": ids[1], "source": source, "recording_key": "fake.wav",
           "claimed_at": datetime.now(timezone.utc), "recording_url": None}
    failures = []
    monkeypatch.setattr(store, "connect", lambda *a: nullcontext("conn"))
    monkeypatch.setattr(store, "has_declared_native_profile", lambda *a: declared)
    monkeypatch.setattr(recordings, "download", lambda *a: pytest.fail("must not download"))
    monkeypatch.setattr(store, "fail_job", lambda *a: failures.append(a))
    def no_asr(*args): pytest.fail("must not call ASR")
    asr = SimpleNamespace(transcribe=no_asr)
    lease = SimpleNamespace(lost=SimpleNamespace(is_set=lambda: False))
    assert worker._process_claim(settings, asr, job, lease)
    assert len(failures) == 1 and failures[0][-1] == "language_not_declared"


def test_profile_evidence_is_bound_to_org_call_and_model(org):
    import os
    db = os.environ["CALLSIGHT_TEST_DATABASE_URL"]
    call = uuid4()
    with store.connect(db) as conn:
        assert not store.has_declared_native_profile(conn, org["id"], call, PROFILE)
        store.audit(conn, org["id"], "test", "call.create", str(call),
                    {"source": "audio", "native_release_profile": PROFILE})
        assert store.has_declared_native_profile(conn, org["id"], call, PROFILE)
        assert not store.has_declared_native_profile(conn, uuid4(), call, PROFILE)
        assert not store.has_declared_native_profile(conn, org["id"], uuid4(), PROFILE)
        assert not store.has_declared_native_profile(conn, org["id"], call, "english/en")
