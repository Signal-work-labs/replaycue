"""Synthetic fixtures for the private coaching workflow and its role boundaries."""
import os
from uuid import uuid4

import pytest

from callsight import store
from callsight.api import app
from callsight.auth import Principal
from callsight.deps import require_workspace

DB_URL = os.environ.get("CALLSIGHT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="requires disposable Postgres")


def test_coaching_action_roles_evidence_and_lifecycle(client, org):
    owner = Principal(org["id"], "user:manager@example.com", admin=True)
    rep = Principal(org["id"], "user:rep@example.com")
    teammate = Principal(org["id"], "user:teammate@example.com")
    outside = Principal(uuid4(), "user:other@example.com", admin=True)
    current = owner

    with store.connect(DB_URL) as conn:
        conn.execute(
            "INSERT INTO workspace_members (org_id, email, invited_by) VALUES (%s, %s, 'fixture-admin')",
            (org["id"], "rep@example.com"),
        )
    result = client.post("/v1/analyze", json={"call_id": "Pilot discovery", "transcript": "[00:18] Sam: The price is above budget."})
    assert result.status_code == 200
    call_id = result.json()["id"]
    create = f"/v1/calls/{call_id}/coaching-actions"
    payload = {"segment_idx": 0, "instruction": "Confirm their budget range.",
               "assignee": "rep@example.com", "due_on": "2030-01-03"}

    app.dependency_overrides[require_workspace] = lambda: current
    try:
        current = outside
        assert client.post(create, json=payload).status_code == 404
        assert client.get("/v1/coaching-actions", params={"call_id": call_id}).status_code == 404
        current = teammate
        assert client.post(create, json=payload).status_code == 403
        current = owner
        assert client.post(create, json={**payload, "segment_idx": 9}).status_code == 404
        assert client.post(create, json={**payload, "assignee": "outside@example.com"}).status_code == 422
        created = client.post(create, json=payload)
        assert created.status_code == 201, created.text
        action = created.json()
        assert action["evidence_start_s"] == 18 and action["evidence_speaker"] == "Sam"
        assert action["evidence_text"] == "The price is above budget."
        assert action["status"] == "assigned" and action["due_on"] == payload["due_on"]
        change = f"/v1/coaching-actions/{action['id']}"
        assert client.patch(change, json={"action": "complete"}).status_code == 409
        assert client.patch(change, json={"action": "acknowledge"}).status_code == 403

        for actor in (outside, teammate):
            current = actor
            assert client.get("/v1/coaching-actions").json()["actions"] == []
            for queue in ("open", "overdue", "ready", "completed"):
                assert client.get("/v1/coaching-actions", params={"queue": queue, "today": "2030-01-04"}).json()["actions"] == []
            assert client.patch(change, json={"action": "acknowledge"}).status_code == 404
        current = rep
        def queue_ids(queue, today="2030-01-04"):
            response = client.get("/v1/coaching-actions", params={"queue": queue, "today": today})
            assert response.status_code == 200, response.text
            return [item["id"] for item in response.json()["actions"]]

        assert queue_ids("overdue") == [action["id"]]
        assert queue_ids("overdue", "2030-01-03") == []
        assert queue_ids("ready") == []
        visible = client.get("/v1/coaching-actions").json()["actions"][0]
        assert visible["can_acknowledge"] is True and visible["can_complete"] is False
        done = client.patch(change, json={"action": "acknowledge"}).json()
        assert done["status"] == "acknowledged"
        assert queue_ids("ready") == [action["id"]]
        assert client.patch(change, json={"action": "acknowledge"}).json()["acknowledged_at"] == done["acknowledged_at"]
        assert client.patch(change, json={"action": "complete"}).status_code == 403
        current = owner
        with store.connect(DB_URL) as conn:
            conn.execute("UPDATE segments SET text = 'Edited transcript' WHERE call_id = %s AND idx = 0", (call_id,))
        snapshot = client.get("/v1/coaching-actions", params={"call_id": call_id}).json()["actions"][0]
        assert snapshot["evidence_available"] is False and snapshot["evidence_text"] == "The price is above budget."
        done = client.patch(change, json={"action": "complete"}).json()
        assert done["status"] == "completed" and done["completed_by"] == owner.actor

        assert queue_ids("completed") == [action["id"]]
        assert queue_ids("open") == queue_ids("overdue") == []

        with store.connect(DB_URL) as conn:
            events = conn.execute("SELECT action FROM audit_log WHERE org_id = %s AND target = %s AND action LIKE 'coaching.%%' ORDER BY id",
                                  (org["id"], action["id"])).fetchall()
        assert [x["action"] for x in events] == ["coaching.assign", "coaching.acknowledge", "coaching.complete"]
        current = owner
        assert client.delete(f"/v1/calls/{call_id}").status_code == 204
        assert client.get("/v1/coaching-actions").json()["actions"] == []
    finally:
        app.dependency_overrides.pop(require_workspace, None)
