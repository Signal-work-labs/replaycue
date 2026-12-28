import hashlib
import hmac
import io
import json
import os
import socket
import uuid
from contextlib import nullcontext

import pytest

from callsight import remote
from callsight.recordings import parse_range

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from callsight import auth, store, worker  # noqa: E402
from callsight.api import app  # noqa: E402
from callsight.config import Settings  # noqa: E402

anon = TestClient(app)
SECRET = "test-secret"
FAKE_ORG = uuid.uuid4()
TRANSCRIPT = "[00:00] Alex: Hi\n[00:05] Priya: Honestly the price is too expensive.\n"


def signed(payload, secret=SECRET):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"x-callsight-signature": sig, "content-type": "application/json"}


def post(payload, secret=SECRET, name="generic", org_id=FAKE_ORG, client=anon):
    body, headers = signed(payload, secret)
    return client.post(f"/v1/orgs/{org_id}/connectors/{name}/webhook", content=body, headers=headers)


# --- pure helpers -------------------------------------------------------------------------


@pytest.mark.parametrize("header,expected", [
    (None, None), ("bytes=0-99", (0, 99)), ("bytes=100-", (100, 999)), ("bytes=-100", (900, 999)),
    ("bytes=900-5000", (900, 999)), ("items=0-1", None), ("bytes=0-1,5-6", None),
])
def test_parse_range(header, expected):
    assert parse_range(header, 1000) == expected


@pytest.mark.parametrize("header", ["bytes=1000-", "bytes=50-10", "bytes=-0"])
def test_parse_range_unsatisfiable(header):
    with pytest.raises(ValueError):
        parse_range(header, 1000)


@pytest.mark.parametrize("url", [
    "http://example.com/a.mp3",          # not https
    "https://127.0.0.1/a.mp3",           # loopback
    "https://10.0.0.5/a.mp3",            # private
    "https://169.254.169.254/latest",    # cloud metadata
    "https://[::1]/a.mp3",
    "file:///etc/passwd",
])
def test_unsafe_urls_are_rejected(url):
    with pytest.raises(remote.UnsafeURL):
        remote.check_url(url)


def test_fetch_connects_to_the_checked_address_only(monkeypatch, tmp_path):
    """DNS rebinding: a second lookup could return an internal IP, so fetch must not look up again."""
    lookups, connects = [], []

    def getaddrinfo(host, port, **kw):
        lookups.append(host)
        ip = "93.184.216.34" if len(lookups) == 1 else "127.0.0.1"  # rebinds after the first answer
        return [(None, None, None, None, (ip, port))]

    def create_connection(address, timeout=None):
        connects.append(address)
        raise ConnectionRefusedError("stop here")  # no real network in tests

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    with pytest.raises(ConnectionRefusedError):
        remote.fetch("https://files.example.com/a.mp3", str(tmp_path / "a.mp3"))
    assert lookups == ["files.example.com"]
    assert connects == [("93.184.216.34", 443)]


def test_pinned_connection_still_verifies_the_hostname():
    conn = remote._PinnedHTTPSConnection("files.example.com", "93.184.216.34", 443, 5)
    assert conn.host == "files.example.com"  # used as server_hostname for SNI and certificate checks
    assert conn._context.check_hostname and conn._context.verify_mode == remote.ssl.CERT_REQUIRED


def test_hostnames_resolving_to_private_addresses_are_rejected(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("192.168.1.10", 443))])
    with pytest.raises(remote.UnsafeURL, match="non-public"):
        remote.check_url("https://recordings.example.com/a.mp3")


# --- webhook endpoint (validation happens before any DB/S3 access) --------------------------


@pytest.fixture
def webhook_env(monkeypatch):
    """Pretend FAKE_ORG exists with SECRET; validation fails before anything is stored."""
    from callsight import store

    from callsight.routers import connectors as router
    monkeypatch.setattr(router, "_prior_delivery", lambda *args: None)
    rejections = []
    monkeypatch.setenv("CALLSIGHT_DATABASE_URL", "postgresql://unused@127.0.0.1:1/x")
    monkeypatch.setattr(store, "connect", lambda url: nullcontext(None))
    monkeypatch.setattr(store, "connector_secret", lambda conn, org_id, name: SECRET if org_id == FAKE_ORG else None)
    monkeypatch.setattr(store, "org_competitors", lambda conn, org_id: ())
    monkeypatch.setattr(
        store, "record_connector_import_rejection",
        lambda conn, org_id, source, failure_code: rejections.append((org_id, source, failure_code)),
    )
    return rejections


def test_webhook_rejects_bad_signature(webhook_env):
    assert post({"transcript": TRANSCRIPT}, secret="wrong").status_code == 401
    url = f"/v1/orgs/{FAKE_ORG}/connectors/generic/webhook"
    assert anon.post(url, json={"transcript": TRANSCRIPT}).status_code == 401


def test_webhook_validates_payload(webhook_env):
    assert post({"call_id": "x"}).status_code == 422                                      # neither
    assert post({"transcript": TRANSCRIPT, "recording_url": "https://a.com/x.mp3"}).status_code == 422  # both
    assert post({"recording_url": "https://127.0.0.1/x.mp3"}).status_code == 422          # SSRF
    assert post({"transcript": 5}).status_code == 422
    assert post({"transcript": "not a timestamped transcript"}).status_code == 422
    assert webhook_env == [
        (FAKE_ORG, "generic", "invalid_payload"),
        (FAKE_ORG, "generic", "invalid_payload"),
        (FAKE_ORG, "generic", "unsafe_recording_url"),
        (FAKE_ORG, "generic", "invalid_payload"),
        (FAKE_ORG, "generic", "invalid_transcript"),
    ]


def test_restricted_release_rejects_raw_connector_audio_before_queue(webhook_env, monkeypatch):
    monkeypatch.setenv("CALLSIGHT_ASR_PROVIDER", "native_ct2_full")
    monkeypatch.setenv("CALLSIGHT_NATIVE_RELEASE_PROFILE", "multilingual-small/en")
    monkeypatch.setattr(remote, "check_url", lambda url: None)
    from callsight import store
    events = []
    monkeypatch.setattr(store, "audit", lambda *args: events.append(args[3]))
    monkeypatch.setattr(store, "create_queued_call", lambda *args, **kwargs: pytest.fail("raw audio queued"))
    result = post({"call_id": "raw", "recording_url": "https://recordings.example.com/call.mp3"})
    assert result.status_code == 422
    assert "English-only" in result.json()["detail"]
    assert events == ["call.import_language_unsupported"]


def test_webhook_unknown_connector_or_org(webhook_env):
    assert post({"transcript": TRANSCRIPT}, name="nope").status_code == 404
    assert post({"transcript": TRANSCRIPT}, org_id=uuid.uuid4()).status_code == 404


def test_one_orgs_secret_does_not_work_for_another(webhook_env, monkeypatch):
    from callsight import store

    other = uuid.uuid4()
    monkeypatch.setattr(store, "connector_secret", lambda conn, org_id, name: {FAKE_ORG: SECRET, other: "other"}[org_id])
    assert post({"transcript": TRANSCRIPT}, org_id=other).status_code == 401


# --- redirects ------------------------------------------------------------------------------


def test_fetch_follows_redirects_but_checks_every_hop(monkeypatch, tmp_path):
    seen = []

    def fake_get(url, path, max_bytes):
        seen.append(url)
        if len(seen) == 1:
            return "/files/a.m4a?sig=1"            # relative: resolved against the first URL
        if len(seen) == 2:
            return "https://127.0.0.1/internal"    # must be refused
        remote.check_url(url)
        return None

    monkeypatch.setattr(remote, "_get", fake_get)
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **k: [
        (None, None, None, None, ("127.0.0.1" if host == "127.0.0.1" else "93.184.216.34", port))])
    with pytest.raises(remote.UnsafeURL):
        remote.fetch("https://zoom.us/rec/download/x?access_token=t", str(tmp_path / "a"))
    assert seen[1] == "https://zoom.us/files/a.m4a?sig=1"


def test_fetch_gives_up_after_too_many_redirects(monkeypatch, tmp_path):
    monkeypatch.setattr(remote, "_get", lambda url, path, max_bytes: "/again")
    with pytest.raises(ValueError, match="redirected more than"):
        remote.fetch("https://zoom.us/a", str(tmp_path / "a"))


# --- Zoom ------------------------------------------------------------------------------------

from callsight.connectors import Unauthorized, ZoomWebhook  # noqa: E402

ZOOM_SECRET = "zoom-secret-token"
NOW = 1_764_600_000


def zoom_signed(payload, secret=ZOOM_SECRET, ts=NOW):
    body = json.dumps(payload).encode()
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    return body, {"x-zm-signature": sig, "x-zm-request-timestamp": str(ts), "content-type": "application/json"}


def zoom_parse(payload, **kw):
    body, headers = zoom_signed(payload, **kw)
    return ZoomWebhook(secret=ZOOM_SECRET, now=NOW).parse(body, headers)


def recording(*files, token="dl-token"):
    return {"event": "recording.completed", "download_token": token, "payload": {"object": {
        "uuid": "abc==", "topic": "Acme discovery", "recording_files": [
            {"file_type": t, "status": "completed", "download_url": f"https://zoom.us/rec/download/{t}"} for t in files]}}}


def test_zoom_url_validation_answers_with_the_hmac_of_the_token():
    inbound = zoom_parse({"event": "endpoint.url_validation", "payload": {"plainToken": "qgg8vlvZRS6UYooatFL8Aw"}})
    expected = hmac.new(ZOOM_SECRET.encode(), b"qgg8vlvZRS6UYooatFL8Aw", hashlib.sha256).hexdigest()
    assert inbound.reply == {"plainToken": "qgg8vlvZRS6UYooatFL8Aw", "encryptedToken": expected}


def test_zoom_rejects_unsigned_stale_or_wrongly_signed_requests():
    payload = {"event": "endpoint.url_validation", "payload": {"plainToken": "v0:1:{}"}}
    body, headers = zoom_signed(payload)
    with pytest.raises(Unauthorized):  # an unsigned handshake would be an HMAC oracle
        ZoomWebhook(secret=ZOOM_SECRET, now=NOW).parse(body, {})
    with pytest.raises(Unauthorized):
        zoom_parse(payload, secret="wrong")
    with pytest.raises(Unauthorized, match="too old"):
        zoom_parse(payload, ts=NOW - 600)
    assert zoom_parse(payload, ts=NOW * 1000).reply  # milliseconds are accepted


def test_zoom_prefers_the_transcript_and_adds_the_download_token():
    inbound = zoom_parse(recording("MP4", "M4A", "TRANSCRIPT", "CHAT"))
    assert inbound.external_id == "Acme discovery"
    assert inbound.recording_url == "https://zoom.us/rec/download/TRANSCRIPT?access_token=dl-token#zoom.vtt"
    assert zoom_parse(recording("MP4", "M4A")).recording_url.endswith("/M4A?access_token=dl-token#zoom.m4a")
    assert worker._extension(zoom_parse(recording("MP4")).recording_url) == ".mp4"


def test_zoom_ignores_other_events_and_recordings_without_usable_files():
    assert zoom_parse({"event": "meeting.started", "payload": {}}).reply == {"ignored": "meeting.started"}
    assert zoom_parse(recording("CHAT", "TIMELINE")).reply["ignored"]


def test_zoom_webhook_endpoint(webhook_env, monkeypatch):
    from callsight import store

    monkeypatch.setattr(store, "connector_secret",
                        lambda conn, org_id, name: ZOOM_SECRET if name == "zoom" and org_id == FAKE_ORG else None)
    monkeypatch.setattr("time.time", lambda: NOW)
    body, headers = zoom_signed({"event": "endpoint.url_validation", "payload": {"plainToken": "abc"}})
    res = anon.post(f"/v1/orgs/{FAKE_ORG}/connectors/zoom/webhook", content=body, headers=headers)
    assert res.status_code == 200 and res.json()["plainToken"] == "abc"
    other = anon.post(f"/v1/orgs/{uuid.uuid4()}/connectors/zoom/webhook", content=body, headers=headers)
    assert other.status_code == 404  # not set up for that org


def test_vtt_to_text():
    from callsight.providers.text_asr import vtt_to_text

    vtt = ("WEBVTT\n\n1\n00:00:01.250 --> 00:00:05.110\nAlex Smith: Hi there.\n\n"
           "2\n01:02:03.000 --> 01:02:05.000\nno speaker\nsecond line\n")
    assert vtt_to_text(vtt) == "[00:01] Alex Smith: Hi there.\n[1:02:03] Speaker: no speaker second line"


def test_ui_is_served():
    res = anon.get("/")
    assert res.status_code == 200 and "<title>ReplayCue — Self-hosted sales call intelligence</title>" in res.text
    assert "innerHTML" not in res.text  # call data must only be rendered as text


# --- with Postgres + MinIO ------------------------------------------------------------------

DB_URL = os.environ.get("CALLSIGHT_TEST_DATABASE_URL")
S3 = os.environ.get("CALLSIGHT_TEST_S3_ENDPOINT")
needs_backends = pytest.mark.skipif(not (DB_URL and S3), reason="needs test Postgres and MinIO")


@pytest.fixture
def backends(monkeypatch, client):
    monkeypatch.setenv("CALLSIGHT_S3_ENDPOINT", S3)
    monkeypatch.setenv("CALLSIGHT_S3_ACCESS_KEY", os.environ["CALLSIGHT_TEST_S3_ACCESS_KEY"])
    monkeypatch.setenv("CALLSIGHT_S3_SECRET_KEY", os.environ["CALLSIGHT_TEST_S3_SECRET_KEY"])
    return Settings.from_env()


class FakeASR:
    def transcribe(self, source, call_id):
        from callsight.providers.text_asr import TextTranscriptParser

        assert open(source, "rb").read() == b"remote-audio"
        return TextTranscriptParser().transcribe(TRANSCRIPT, call_id)


@needs_backends
def test_webhook_transcript_is_analyzed_and_stored(backends, client, org):
    res = post({"call_id": "hook-text", "transcript": TRANSCRIPT}, secret=org["webhook_secret"], org_id=org["id"])
    assert res.status_code == 200 and res.json()["status"] == "done"
    retry = post({"call_id": "hook-text", "transcript": TRANSCRIPT}, secret=org["webhook_secret"], org_id=org["id"])
    assert retry.status_code == 200 and retry.json() == res.json()
    call = client.get(f"/v1/calls/{res.json()['id']}").json()
    assert call["source"] == "generic" and call["has_recording"] is False
    assert any(i["kind"] == "pricing_objection" for i in call["insights"])


@needs_backends
def test_webhook_recording_url_is_fetched_by_worker_and_playable(backends, monkeypatch, client, org):
    while worker.process_one(backends, FakeASR()):  # drain leftovers from other tests
        pass

    def fake_fetch(url, path, max_bytes=remote.MAX_BYTES):
        assert url == "https://recordings.example.com/calls/42.mp3"
        open(path, "wb").write(b"remote-audio")

    monkeypatch.setattr(remote, "check_url", lambda url: None)  # example.com is not actually resolvable here
    monkeypatch.setattr(remote, "fetch", fake_fetch)
    res = post({"call_id": "hook-audio", "recording_url": "https://recordings.example.com/calls/42.mp3"},
               secret=org["webhook_secret"], org_id=org["id"])
    assert res.status_code == 200 and res.json()["status"] == "queued"
    assert worker.process_one(backends, FakeASR())

    call_id = res.json()["id"]
    call = client.get(f"/v1/calls/{call_id}").json()
    assert call["status"] == "done" and call["has_recording"] is True
    whole = client.get(f"/v1/calls/{call_id}/recording")
    assert whole.status_code == 200 and whole.content == b"remote-audio" and whole.headers["accept-ranges"] == "bytes"
    part = client.get(f"/v1/calls/{call_id}/recording", headers={"range": "bytes=7-"})
    assert part.status_code == 206 and part.content == b"audio" and part.headers["content-range"] == "bytes 7-11/12"
    assert client.get(f"/v1/calls/{call_id}/recording", headers={"range": "bytes=50-"}).status_code == 416
    # The signed link from the detail response plays without an API key; a tampered one does not.
    link = call["recording_link"]
    assert anon.get(link).content == b"remote-audio"
    assert anon.get(link.replace("sig=", "sig=0")).status_code == 401
    assert anon.get(f"/v1/calls/{call_id}/recording").status_code == 401
    assert anon.get(link.replace("by=api-key%3A", "by=session%3A")).status_code == 401
    reads = [r for r in client.get("/v1/audit").json()
             if r["action"] == "recording.read" and r["target"] == str(call_id)]
    assert any(r["actor"] == "key:pytest" and r["details"]["signed_link"] for r in reads)

    # Revoking a separate key also revokes links it issued.
    with store.connect(DB_URL) as conn:
        key, key_id = auth.add_key(conn, org["id"], "listener", False, "test", purpose="read")
    listener = TestClient(app, headers={"authorization": f"Bearer {key}"})
    listener_link = listener.get(f"/v1/calls/{call_id}").json()["recording_link"]
    assert anon.get(listener_link).status_code == 200
    assert client.delete(f"/v1/keys/{key_id}").status_code == 204
    assert anon.get(listener_link).status_code == 401


@needs_backends
def test_zoom_transcript_is_imported_by_the_worker_without_audio(backends, monkeypatch, client, org):
    from callsight import store

    while worker.process_one(backends, FakeASR()):  # drain leftovers from other tests
        pass
    with store.connect(DB_URL) as conn:
        store.set_connector_secret(conn, org["id"], "zoom", ZOOM_SECRET, "test")
    vtt = "WEBVTT\n\n1\n00:00:02.000 --> 00:00:04.000\nAlex: Hi Priya\n\n2\n00:00:09.000 --> 00:00:12.000\nPriya: The price is too expensive.\n"

    def fake_fetch(url, path, max_bytes=remote.MAX_BYTES):
        assert url.startswith("https://zoom.us/rec/download/TRANSCRIPT?access_token=dl-token")
        open(path, "w").write(vtt)

    class NoASR:
        def transcribe(self, *a):
            raise AssertionError("a Zoom transcript must not go through speech-to-text")

    monkeypatch.setattr(remote, "check_url", lambda url: None)
    monkeypatch.setattr(remote, "fetch", fake_fetch)
    monkeypatch.setattr("time.time", lambda: NOW)
    body, headers = zoom_signed(recording("M4A", "TRANSCRIPT"))
    res = anon.post(f"/v1/orgs/{org['id']}/connectors/zoom/webhook", content=body, headers=headers)
    assert res.status_code == 200 and res.json()["status"] == "queued"
    monkeypatch.undo()  # real clock again for the database and worker
    monkeypatch.setenv("CALLSIGHT_DATABASE_URL", DB_URL)
    monkeypatch.setattr(remote, "fetch", fake_fetch)
    assert worker.process_one(backends, NoASR())
    call = client.get(f"/v1/calls/{res.json()['id']}").json()
    assert call["status"] == "done" and call["source"] == "zoom" and call["call_id"] == "Acme discovery"
    assert call["speakers"] == ["Alex", "Priya"] and call["has_recording"] is False
    assert "pricing_objection" in {i["kind"] for i in call["insights"]}


@needs_backends
def test_uploaded_recording_is_playable(backends, client):
    res = client.post("/v1/calls/upload", files={"file": ("c.wav", io.BytesIO(b"RIFFdata"))})
    assert client.get(f"/v1/calls/{res.json()['id']}/recording").content == b"RIFFdata"


def test_webhook_size_bound_for_normal_requests(webhook_env, monkeypatch):
    from callsight.routers import connectors as router

    payload, headers = signed({"call_id": "sample", "transcript": TRANSCRIPT})
    url = f"/v1/orgs/{FAKE_ORG}/connectors/generic/webhook"
    monkeypatch.setattr(router, "MAX_WEBHOOK_BYTES", len(payload) - 1)
    assert anon.post(url, content=payload, headers=headers).status_code == 413
    assert anon.post(url, content=iter((payload[:10], payload[10:])), headers=headers).status_code == 413


def test_verified_retry_returns_existing_call(webhook_env, monkeypatch):
    from callsight.routers import connectors as router

    call_id = uuid.uuid4()
    seen = []

    def lookup(conn, org_id, name, ref):
        seen.append((org_id, name, ref))
        return {"id": call_id, "status": "done"}

    monkeypatch.setattr(router, "_prior_delivery", lookup)
    response = post({"transcript": TRANSCRIPT})
    assert response.status_code == 200
    assert response.json() == {"id": str(call_id), "status": "done"}
    assert len(seen) == 1 and seen[0][:2] == (FAKE_ORG, "generic")
    assert seen[0][2].startswith("webhook-sha256:")

def test_zoom_dedup_key_is_stable_when_token_changes():
    a = recording("TRANSCRIPT", token="first")
    b = recording("TRANSCRIPT", token="second")
    for p in (a, b):
        p["payload"]["object"]["recording_files"][0]["id"] = "file-1"
    assert zoom_parse(a).source_ref == zoom_parse(b).source_ref
    assert zoom_parse(a).recording_url != zoom_parse(b).recording_url
    b["payload"]["object"]["recording_files"][0]["id"] = "file-2"
    assert zoom_parse(a).source_ref != zoom_parse(b).source_ref
    assert zoom_parse(recording("TRANSCRIPT")).source_ref is None


@needs_backends
def test_zoom_expiry_waits_for_fresh_delivery_and_recovers_same_import(backends, monkeypatch, client, org):
    while worker.process_one(backends, FakeASR()):
        pass
    with store.connect(DB_URL) as conn:
        store.set_connector_secret(conn, org["id"], "zoom", ZOOM_SECRET, "test")
        other_key = auth.create_key(conn, f"separate-{uuid.uuid4()}", "outsider")
    other = TestClient(app, headers={"authorization": f"Bearer {other_key}"})
    monkeypatch.setattr(remote, "check_url", lambda url: None)
    monkeypatch.setattr("time.time", lambda: NOW)
    url = f"/v1/orgs/{org['id']}/connectors/zoom/webhook"

    def send(token, timestamp):
        payload = recording("TRANSCRIPT", token=token)
        obj = payload["payload"]["object"]
        obj["uuid"] = "synthetic-recovery-occurrence"
        obj["recording_files"][0]["id"] = "synthetic-transcript"
        body, headers = zoom_signed(payload, ts=timestamp)
        response = anon.post(url, content=body, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    def fetch(url, path, max_bytes=remote.MAX_BYTES):
        if "access_token=expired-fixture" in url:
            raise remote.RemoteHTTPError(403)
        assert "access_token=fresh-fixture" in url
        with open(path, "w") as out:
            out.write("WEBVTT\n\n1\n00:00:02.000 --> 00:00:04.000\nAlex: Hi Priya\n")

    monkeypatch.setattr(remote, "fetch", fetch)
    first = send("expired-fixture", NOW)
    call_id = first["id"]
    assert send("different-while-queued", NOW + 1) == first
    assert worker.process_one(backends, FakeASR())
    failure = next(i for i in client.get("/v1/imports?status=failed").json()["imports"] if i["id"] == call_id)
    assert failure["needs_fresh_source"] and failure["can_resume_from_zoom"] and not failure["can_retry"]
    assert "fixture" not in str(failure)
    assert client.post(f"/v1/imports/{call_id}/retry").status_code == 409
    assert other.post(f"/v1/imports/{call_id}/retry").status_code == 404
    assert send("expired-fixture", NOW + 1)["status"] == "failed"
    assert send("older-fixture", NOW - 1)["status"] == "failed"
    fresh = send("fresh-fixture", NOW + 2)
    assert fresh == {"id": call_id, "status": "queued"}
    assert send("fresh-fixture", NOW + 3) == fresh
    assert worker.process_one(backends, FakeASR())
    assert client.get(f"/v1/calls/{call_id}").json()["status"] == "done"
    assert send("later-fixture", NOW + 4) == {"id": call_id, "status": "done"}
    with store.connect(DB_URL) as conn:
        row = conn.execute("SELECT recording_url FROM calls WHERE id = %s", (call_id,)).fetchone()
        assert row["recording_url"] is None
    events = client.get(f"/v1/imports/{call_id}/history").json()["events"]
    assert [e["status"] for e in events] == ["done", "processing", "queued", "failed", "processing", "queued"]
