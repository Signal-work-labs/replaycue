import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from fastapi.testclient import TestClient

from callsight import auth, store
from callsight.api import app


def test_import_history_and_concurrent_retry(client, org):
    db_url = os.environ["CALLSIGHT_TEST_DATABASE_URL"]
    call_id = uuid4()
    unavailable = uuid4()
    with store.connect(db_url) as conn:
        store.create_queued_call(
            conn, org["id"], call_id, "Import to retry", recording_url="https://example.com/demo.vtt?token=private",
            source="zoom",
        )
        old_claim = conn.execute(
            "UPDATE calls SET status = 'processing', claimed_at = now() WHERE id = %s RETURNING claimed_at",
            (call_id,),
        ).fetchone()["claimed_at"]
        store.fail_job(conn, call_id, old_claim, "Internal message with private token", "download")
        conn.execute(
            "INSERT INTO calls (id, org_id, status) VALUES (%s, %s, 'failed')", (unavailable, org["id"])
        )
        conn.execute("DELETE FROM call_import_events WHERE call_id = %s", (unavailable,))
        outsider = auth.create_key(conn, f"other-{uuid4().hex}", "outsider")

    url = f"/v1/imports/{call_id}"
    imports = client.get("/v1/imports?status=failed").json()["imports"]
    item = next(item for item in imports if item["id"] == str(call_id))
    assert item["can_retry"] and item["failure_code"] == "download"
    assert "private" not in str(item)
    events = client.get(f"{url}/history").json()["events"]
    assert [event["status"] for event in events] == ["failed", "processing", "queued"]
    assert events[0]["failure_code"] == "download" and "private" not in str(events)
    assert client.get(f"/v1/imports/{unavailable}/history").json()["events"] == []
    assert client.post(f"/v1/imports/{unavailable}/retry").status_code == 409

    other = TestClient(app, headers={"authorization": f"Bearer {outsider}"})
    assert other.get("/v1/imports").json()["imports"] == []
    assert other.get(f"{url}/history").status_code == 404
    assert other.post(f"{url}/retry").status_code == 404

    with ThreadPoolExecutor(max_workers=2) as pool:
        posts = [pool.submit(client.post, f"{url}/retry") for _ in range(2)]
    responses = [post.result() for post in posts]
    assert sorted(response.status_code for response in responses) == [202, 409]
    assert next(response for response in responses if response.status_code == 202).json() == {
        "id": str(call_id), "status": "queued",
    }

    with store.connect(db_url) as conn:
        new_claim = conn.execute(
            "UPDATE calls SET status = 'processing', claimed_at = clock_timestamp() WHERE id = %s RETURNING claimed_at",
            (call_id,),
        ).fetchone()["claimed_at"]
        store.fail_job(conn, call_id, old_claim, "Late failure from an old worker", "analysis")
        assert conn.execute("SELECT status FROM calls WHERE id = %s", (call_id,)).fetchone()["status"] == "processing"
        store.fail_job(conn, call_id, new_claim, "Another error", "transcription")

    events = client.get(f"{url}/history").json()["events"]
    assert [event["status"] for event in events] == ["failed", "processing", "queued", "failed", "processing", "queued"]
    assert events[0]["failure_code"] == "transcription"
    retries = [entry for entry in client.get("/v1/audit").json() if entry["action"] == "call.import_retry"]
    assert [entry["target"] for entry in retries] == [str(call_id)]
