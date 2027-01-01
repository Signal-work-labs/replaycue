"""Outcome cues are literal, bounded, read-only and scoped to the existing call."""
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from callsight import auth, store
from callsight.api import app
from callsight.review_cues import MAX_PER_KIND, review_cues


def line(idx, text, start_s=None):
    return {"id": idx, "start_s": idx + 0.375 if start_s is None else start_s,
            "speaker": "Unverified speaker", "text": text}


def test_literal_cues_keep_exact_ids_timestamps_and_original_wording():
    result = review_cues([
        line(5, "We agreed to pilot it. I'll send the brief."),
        line(13, "Maybe we should discuss this?"),
        line(29, "We're going with the small test."),
        line(48, "We did not decide."),
        line(73, "We'll prepare the materials next week."),
        line(85, "We decided to try it.", float("nan")),
        line(88, "I will send a draft.", -1),
    ])
    assert result["counts"] == {"decision": 2, "follow_up": 2}
    assert [(c["kind"], c["segment_id"], c["start_s"], c["phrase"]) for c in result["cues"]] == [
        ("decision", 5, 5.375, "We agreed to"),
        ("follow_up", 5, 5.375, "I'll send"),
        ("decision", 29, 29.375, "We're going with"),
        ("follow_up", 73, 73.375, "We'll prepare"),
    ]
    assert all(set(c) == {"kind", "segment_id", "start_s", "phrase"} for c in result["cues"])


def test_empty_and_bounded_lexical_cues_never_infer_completion_or_assignees():
    assert review_cues([])["counts"] == {"decision": 0, "follow_up": 0}
    result = review_cues([line(i, "We agreed to a pilot. I will send it.") for i in range(90)])
    assert result["counts"] == {"decision": 90, "follow_up": 90}
    assert result["limit_per_kind"] == MAX_PER_KIND
    assert len(result["cues"]) == MAX_PER_KIND * 2
    assert result["cues"][-1]["segment_id"] == MAX_PER_KIND - 1


def test_real_call_response_outcomes_remain_read_only_org_scoped(client, org):
    # The test database is supplied by the existing integration fixture and is disposable.
    import os
    transcript = "[00:04] Alice: We agreed to a pilot.\n[00:17] Bob: I will send the next draft.\n[00:31] Alice: Thanks."
    made = client.post("/v1/analyze", json={"call_id": "Synthetic outcome review", "transcript": transcript})
    assert made.status_code == 200, made.text
    call_url = f"/v1/calls/{made.json()['id']}"
    first = client.get(call_url)
    assert first.status_code == 200 and first.headers["cache-control"] == "private, no-store"
    assert first.json()["review_cues"]["counts"] == {"decision": 1, "follow_up": 1}
    with store.connect(os.environ["CALLSIGHT_TEST_DATABASE_URL"]) as conn:
        # Verify the new evidence pass does not depend on an analyzed rep or claim speaker identity.
        conn.execute("UPDATE segments SET speaker='Unverified speaker', start_s=17.375 WHERE call_id=%s AND idx=1", (made.json()["id"],))
        conn.execute("UPDATE calls SET stats=%s, rep_speaker=NULL WHERE id=%s",
                     (Jsonb({"speaker_attribution": "unverified", "transcription_status": "partial",
                                  "unclear_audio": [{"start_s": 7.1, "end_s": 8.3}]}), made.json()["id"]))
        other = auth.create_key(conn, f"other-{uuid4()}", "other", admin=True)
        read_key, _ = auth.add_key(conn, org["id"], "cue-reader", False, "test", purpose="read")
        ingest_key, _ = auth.add_key(conn, org["id"], "cue-ingest", False, "test", purpose="import")
    retrieved = client.get(call_url).json()
    assert retrieved["speaker_attribution"] == "unverified" and retrieved["transcription_status"] == "partial"
    assert retrieved["review_cues"]["cues"][1]["start_s"] == 17.375
    assert retrieved["review_cues"]["cues"][1]["phrase"] == "I will send"
    assert retrieved["comments"] == []
    assert TestClient(app, headers={"authorization": f"Bearer {read_key}"}).get(call_url).json()["review_cues"] == retrieved["review_cues"]
    assert TestClient(app, headers={"authorization": f"Bearer {other}"}).get(call_url).status_code == 404
    assert TestClient(app, headers={"authorization": f"Bearer {ingest_key}"}).get(call_url).status_code == 403
    assert TestClient(app).get(call_url).status_code == 401
