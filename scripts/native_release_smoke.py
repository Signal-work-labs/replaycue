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
    previous = json.loads(state.read_text()) if verify_previous else None
    name = previous["org"] if previous else "qualification-" + uuid.uuid4().hex
    with store.connect(settings.database_url) as conn:
        token = auth.create_key(conn, name, "qualification", admin=True)
    client.headers["Authorization"] = "Bearer " + token
    if previous:
        call_id = previous["call_id"]
    else:
        with fixture.open("rb") as recording:
            response = client.post("/v1/calls/upload", files={"file": ("public.ogg", recording)}, data={"call_id": name})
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
    assert detail["call_id"] == name and detail["speakers"] == ["Speaker 1"]
    assert detail["stats"] is not None and detail["summary"]
    # Validate the real object remains downloadable through the app.
    response = client.get(f"/v1/calls/{call_id}/recording", headers={"Range": "bytes=0-15"})
    assert response.status_code == 206 and response.content == fixture.read_bytes()[:16]
    assert len(detail["segments"]) > 5 and detail["duration_s"] > 100
    if previous:
        assert detail["segments"] == previous["segments"]
        print("Rollback API read the identical stored transcript and audio bytes")
    else:
        state.write_text(json.dumps({"org": name, "call_id": call_id, "segments": detail["segments"]}))
        print("Real HTTP upload, MinIO, Postgres queue, ASR, report and ranged playback passed:",
              round(detail["duration_s"], 1), "seconds,", len(detail["segments"]), "turns")
