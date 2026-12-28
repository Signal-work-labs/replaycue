"""Exercise the actual HTTP -> S3 -> DB -> worker -> native ASR -> report path.

Only run inside the disposable qualification project. Never use customer data.
"""
from pathlib import Path
import hashlib
import json
import sys
import time
import uuid

import httpx

from callsight import auth, store
from callsight.config import Settings

settings = Settings.from_env()
assert settings.database_url == "postgresql://callsight:callsight-dev-only@db:5432/callsight"
assert settings.s3_endpoint == "minio:9000" and settings.llm_provider == "none"
fixture = Path("/tmp/native-qualification.ogg")
assert hashlib.sha256(fixture.read_bytes()).hexdigest() == "4aa8dbc00718617339a95f41727d74ae44db1df1e89ca781ecb23636de25224d"
origin = "http://127.0.0.1:8000"
with httpx.Client(base_url=origin, timeout=30) as client:
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/v1/calls").status_code == 401
    state = Path("/tmp/native-qualification-state.json")
    verify_previous = len(sys.argv) == 2 and sys.argv[1] == "--verify-existing"
    legacy_rehearsal = len(sys.argv) == 2 and sys.argv[1] == "--legacy"
    previous = json.loads(state.read_text()) if verify_previous else None
    name = previous["org"] if previous else "qualification-" + uuid.uuid4().hex
    with store.connect(settings.database_url) as conn:
        token = auth.create_key(conn, name, "qualification", admin=True)
    client.headers["Authorization"] = "Bearer " + token
    if previous:
        call_id = previous["call_id"]
    else:
        if settings.native_release_profile and not legacy_rehearsal:
            for language in ("", "hi", "auto", "en-hi"):
                with fixture.open("rb") as recording:
                    denied = client.post("/v1/calls/upload", files={"file": ("public.ogg", recording)},
                                         data={"recording_language": language, "call_id": "unsupported-profile"})
                assert denied.status_code == 422 and "English-only" in denied.json()["detail"]
            print("Missing, Hindi, auto and mixed-language declaration rejected")
        with fixture.open("rb") as recording:
            response = client.post("/v1/calls/upload", files={"file": ("public.ogg", recording)}, data={"call_id": name, **({"recording_language": "en"} if not legacy_rehearsal else {}), **({"rep_name": "Fictional Rep", "customer_name": "Fictional Customer"} if not legacy_rehearsal else {})})
        assert response.status_code == 202, response.status_code
        call_id = response.json()["id"]
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        response = client.get(f"/v1/calls/{call_id}")
        response.raise_for_status()
        detail = response.json()
        if detail["status"] == "failed":
            raise AssertionError("real worker failed: " + str(detail.get("error")))
        if detail["status"] == "done":
            break
        time.sleep(2)
    else:
        raise AssertionError("real worker did not finish")
    assert detail["call_id"] == name
    if legacy_rehearsal:
        assert detail["speakers"] == ["Speaker 1"]
    else:
        assert detail["speakers"] == ["Unverified speaker"]
        assert {seg["speaker"] for seg in detail["segments"]} == {"Unverified speaker"}
        assert detail["rep_speaker"] is None and detail["talk_share"] == {}
        assert detail["stats"] == {"speaker_attribution": "unverified"}
        if not verify_previous:
            assert detail["speaker_attribution"] == "unverified"
            assert client.get(f"/v1/calls/{call_id}/follow-up").status_code == 409
            assert client.put(f"/v1/calls/{call_id}/speakers", json={"names": {"Unverified speaker": "Fictional Rep"}, "rep": "Fictional Rep"}).status_code == 409
    assert detail["stats"] is not None and detail["summary"]
    # Validate the real object remains downloadable through the app.
    response = client.get(f"/v1/calls/{call_id}/recording", headers={"Range": "bytes=0-15"})
    assert response.status_code == 206 and response.content == fixture.read_bytes()[:16]
    word_count = sum(len(turn["text"].split()) for turn in detail["segments"])
    assert word_count > 300
    if not legacy_rehearsal:
        # Native includes the actual decoded duration, not last-turn approximation.
        assert len(detail["segments"]) > 5 and abs(detail["duration_s"] - 169.169) < .01
    if not verify_previous and not legacy_rehearsal:
        response = client.post(f"/v1/calls/{call_id}/reanalyze")
        response.raise_for_status()
        refreshed = response.json()
        assert refreshed["duration_s"] == detail["duration_s"] and refreshed["segments"] == detail["segments"]
        assert refreshed["stats"] == detail["stats"] and refreshed["rep_speaker"] is None
        assert refreshed["speaker_attribution"] == "unverified"
    if previous:
        assert detail["segments"] == previous["segments"] and detail["duration_s"] == previous["duration_s"]
        print("Rollback API read the identical stored transcript and audio bytes")
    else:
        state.write_text(json.dumps({"org": name, "call_id": call_id, "segments": detail["segments"], "duration_s": detail["duration_s"]}))
        print("Real HTTP upload, MinIO, Postgres queue, ASR, report and ranged playback passed:",
              round(detail["duration_s"], 1), "seconds,", len(detail["segments"]), "turns,", word_count, "words")

    # Exercise a second real recording/format without the reference Python service.
    if not verify_previous and not legacy_rehearsal:
        other = Path("/tmp/native-qualification-jfk.flac")
        assert hashlib.sha256(other.read_bytes()).hexdigest() == "63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715"
        with other.open("rb") as recording:
            response = client.post("/v1/calls/upload", files={"file": ("speech.flac", recording)}, data={"call_id": name+"-second", "recording_language": "en"})
        assert response.status_code == 202, response.status_code
        second_id = response.json()["id"]
        for _ in range(180):
            detail2 = client.get(f"/v1/calls/{second_id}").json()
            if detail2["status"] == "failed":
                raise AssertionError("second real worker job failed: " + str(detail2.get("error")))
            if detail2["status"] == "done":
                break
            time.sleep(2)
        else:
            raise AssertionError("second real recording did not finish")
        transcript2 = " ".join(turn["text"] for turn in detail2["segments"])
        assert len(transcript2.split()) >= 15 and "country" in transcript2.lower()
        assert 10 <= detail2["duration_s"] <= 12 and detail2["summary"] and detail2["stats"]
        assert detail2["speakers"] == ["Unverified speaker"] and detail2["speaker_attribution"] == "unverified"
        assert detail2["stats"] == {"speaker_attribution": "unverified"} and detail2["rep_speaker"] is None
        response = client.get(f"/v1/calls/{second_id}/recording", headers={"Range": "bytes=0-15"})
        assert response.status_code == 206 and response.content == other.read_bytes()[:16]
        with store.connect(settings.database_url) as conn:
            assert conn.execute("SELECT 1").fetchone() is not None
        print("Second real FLAC upload, Postgres queue, report and playback passed:", len(transcript2.split()), "words")
