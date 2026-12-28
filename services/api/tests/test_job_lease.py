"""A real Postgres lease survives long processing without permitting stale writes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from pathlib import Path
import threading
import time
from uuid import uuid4

import pytest

from callsight import store, worker
from callsight.config import Settings
from callsight.models import Segment, Transcript
from callsight.service import analyze_transcript

DB = os.environ.get("CALLSIGHT_TEST_DATABASE_URL")


def oldest(conn, org_id, call_id, name):
    store.create_queued_call(conn, org_id, call_id, name, recording_key=f"{call_id}/recording.wav")
    conn.execute("UPDATE calls SET created_at = '1900-01-01' WHERE id = %s", (call_id,))


def test_claim_renewal_and_expiry_fence_all_writes(org):
    call, sentinel = uuid4(), uuid4()
    transcript = Transcript("lease", [Segment(0, 0, "Speaker 1", "Thanks for joining.")])
    report = analyze_transcript(transcript, settings=Settings(llm_provider="none"))
    try:
        with store.connect(DB) as conn:
            oldest(conn, org["id"], call, "lease")
            claim = store.claim_job(conn)
            assert claim["id"] == call
            # Model a three-hour job with a recent heartbeat, without a wall-clock wait.
            old = conn.execute(
                "UPDATE calls SET claimed_at = clock_timestamp()-interval '3 hours', "
                "claim_heartbeat_at=clock_timestamp()-interval '1 minute' WHERE id=%s RETURNING claimed_at",
                (call,),
            ).fetchone()["claimed_at"]
            history = conn.execute("SELECT count(*) AS n FROM call_import_events WHERE call_id=%s", (call,)).fetchone()["n"]
            assert store.renew_job(conn, call, old)
            assert conn.execute("SELECT claimed_at FROM calls WHERE id=%s", (call,)).fetchone()["claimed_at"] == old
            assert conn.execute("SELECT count(*) AS n FROM call_import_events WHERE call_id=%s", (call,)).fetchone()["n"] == history
            oldest(conn, org["id"], sentinel, "lease-sentinel")
            other = store.claim_job(conn)
            assert other["id"] == sentinel  # live long-running job was not reclaimed
            store.fail_job(conn, sentinel, other["claimed_at"], "test complete", "analysis")

            conn.execute("UPDATE calls SET claim_heartbeat_at=clock_timestamp()-interval '3 hours' WHERE id=%s", (call,))
            assert not store.renew_job(conn, call, old)  # no resurrection after expiry
            assert not store.set_recording_key(conn, call, old, "old/recording.wav")
            assert not store.complete_job(conn, call, old, transcript, report)
            store.fail_job(conn, call, old, "stale before reclaim", "analysis")
            assert conn.execute("SELECT status FROM calls WHERE id=%s", (call,)).fetchone()["status"] == "processing"

            new = store.claim_job(conn)
            assert new["id"] == call and new["claimed_at"] != old
            assert not store.renew_job(conn, call, old)
            assert not store.set_recording_key(conn, call, old, "old/recording.wav")
            assert not store.complete_job(conn, call, old, transcript, report)
            store.fail_job(conn, call, old, "stale after reclaim", "analysis")
            assert store.set_recording_key(conn, call, new["claimed_at"], "new/recording.wav")
            assert store.complete_job(conn, call, new["claimed_at"], transcript, report)
            row = conn.execute("SELECT status,recording_key,claimed_at,claim_heartbeat_at FROM calls WHERE id=%s", (call,)).fetchone()
            assert row == {"status": "done", "recording_key": "new/recording.wav", "claimed_at": None, "claim_heartbeat_at": None}
    finally:
        with store.connect(DB) as conn:
            conn.execute("DELETE FROM calls WHERE id IN (%s,%s)", (call, sentinel))


def test_worker_renews_while_asr_blocks_and_discards_stolen_attempt(org, monkeypatch):
    call = uuid4()
    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr(worker, "CLAIM_HEARTBEAT_S", .05)
    monkeypatch.setattr(worker.recordings, "download", lambda settings, key, path: Path(path).write_bytes(b"fixture"))

    class BlockedASR:
        def transcribe(self, source, call_id):
            started.set()
            assert release.wait(10)
            return Transcript(call_id, [Segment(0, 0, "Speaker 1", "Thanks for joining.")])

    with store.connect(DB) as conn:
        oldest(conn, org["id"], call, "blocked")
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(worker.process_one, Settings(database_url=DB, llm_provider="none"), BlockedASR())
            try:
                assert started.wait(5)
                deadline = time.monotonic()+5
                while True:
                    with store.connect(DB) as conn:
                        row = conn.execute("SELECT claimed_at,claim_heartbeat_at FROM calls WHERE id=%s", (call,)).fetchone()
                    if row["claim_heartbeat_at"] > row["claimed_at"] + timedelta(milliseconds=10):
                        break
                    assert time.monotonic() < deadline, "heartbeat did not advance"
                    time.sleep(.03)
                old = row["claimed_at"]
                with store.connect(DB) as conn:
                    conn.execute("UPDATE calls SET claim_heartbeat_at=clock_timestamp()-interval '3 hours' WHERE id=%s", (call,))
                    new = store.claim_job(conn)
                    assert new["id"] == call and new["claimed_at"] != old
                release.set()
                assert work.result(timeout=10)
                with store.connect(DB) as conn:
                    row = conn.execute("SELECT status, claimed_at FROM calls WHERE id=%s", (call,)).fetchone()
                    assert row == {"status": "processing", "claimed_at": new["claimed_at"]}
                    assert conn.execute("SELECT count(*) AS n FROM segments WHERE call_id=%s", (call,)).fetchone()["n"] == 0
            finally:
                release.set()
    finally:
        with store.connect(DB) as conn:
            conn.execute("DELETE FROM calls WHERE id=%s", (call,))


def test_stale_remote_recording_never_overwrites_other_attempt(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from datetime import datetime, timezone
    call = uuid4()
    keys, removed = [], []
    monkeypatch.setattr(worker.remote, "fetch", lambda url, path: Path(path).write_bytes(b"fixture"))
    monkeypatch.setattr(worker.recordings, "upload_file", lambda settings, key, path, content_type: keys.append(key))
    monkeypatch.setattr(worker.recordings, "remove", lambda settings, key: removed.append(key))
    monkeypatch.setattr(store, "connect", lambda _: nullcontext(object()))
    monkeypatch.setattr(store, "set_recording_key", lambda *args: False)
    claim = datetime.now(timezone.utc)
    lease = worker.JobLease("unused", call, claim)
    for _ in range(2):
        with pytest.raises(worker.LeaseLost):
            worker._fetch_into_storage(Settings(), call, claim, "https://example.com/fixture.wav", str(tmp_path), lease)
    assert len(set(keys)) == 2 and removed == keys
    assert all(k.startswith(f"{call}/recording-") and k.endswith(".wav") for k in keys)
