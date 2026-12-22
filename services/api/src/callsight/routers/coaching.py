"""Private evidence-linked coaching work for workspace admins and assignees."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .. import store
from ..auth import Principal
from ..config import Settings
from ..deps import database_url, require_workspace

router = APIRouter(prefix="/v1", tags=["coaching actions"])
EVIDENCE_CHECK = (
    "EXISTS (SELECT 1 FROM segments s WHERE s.call_id = a.call_id AND s.idx = a.segment_idx "
    "AND s.start_s = a.evidence_start_s AND s.speaker = a.evidence_speaker AND s.text = a.evidence_text)"
    " AS evidence_available "
)


class NewAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    segment_idx: int = Field(ge=0, le=2147483647)
    instruction: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    assignee: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=320)]
    due_on: date


class StatusChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["acknowledge", "complete"]


def public_action(row: dict, principal: Principal) -> dict:
    pending = row["acknowledged_at"] is None
    complete = row["completed_at"] is not None
    return {
        **{key: value for key, value in row.items() if key != "org_id"},
        "status": "completed" if complete else "assigned" if pending else "acknowledged",
        "can_acknowledge": pending and principal.subject == f"user:{row['assignee']}",
        "can_complete": principal.admin and not pending and not complete,
    }


@router.get("/coaching-actions")
def list_actions(
    call_id: UUID | None = None,
    queue: Literal["all", "open", "overdue", "ready", "completed"] = "all",
    today: date | None = None,
    offset: int = Query(0, ge=0, le=10000),
    principal: Principal = Depends(require_workspace),
) -> dict:
    if queue == "overdue" and today is None:
        raise HTTPException(status_code=422, detail="A local date is required for overdue actions")
    with store.connect(database_url(Settings.from_env())) as conn:
        if call_id and not conn.execute(
            "SELECT 1 FROM calls WHERE org_id = %s AND id = %s AND status = 'done'",
            (principal.org_id, call_id),
        ).fetchone():
            raise HTTPException(status_code=404, detail="Finished call not found")
        rows = conn.execute(
            "SELECT a.*, c.external_id AS call_name, " + EVIDENCE_CHECK + "FROM coaching_actions a "
            "JOIN calls c ON c.id = a.call_id AND c.org_id = a.org_id "
            "WHERE a.org_id = %s AND (%s OR %s = 'user:' || a.assignee) "
            "AND (%s::uuid IS NULL OR a.call_id = %s) "
            "AND (%s = 'all' OR (%s = 'open' AND a.completed_at IS NULL) "
            "OR (%s = 'overdue' AND a.completed_at IS NULL AND a.due_on < %s::date) "
            "OR (%s = 'ready' AND a.completed_at IS NULL AND a.acknowledged_at IS NOT NULL) "
            "OR (%s = 'completed' AND a.completed_at IS NOT NULL)) "
            "ORDER BY (a.completed_at IS NOT NULL), a.due_on, a.id LIMIT 26 OFFSET %s",
            (principal.org_id, principal.admin, principal.subject, call_id, call_id,
             queue, queue, queue, today, queue, queue, offset),
        ).fetchall()
        assignees = conn.execute(
            "SELECT email FROM workspace_members WHERE org_id = %s AND revoked_at IS NULL ORDER BY email",
            (principal.org_id,),
        ).fetchall() if principal.admin and call_id else []
    return {"actions": [public_action(x, principal) for x in rows[:25]],
            "assignees": [x["email"] for x in assignees], "has_more": len(rows) > 25}


@router.post("/calls/{call_id}/coaching-actions", status_code=201)
def create_action(call_id: UUID, body: NewAction, principal: Principal = Depends(require_workspace)) -> dict:
    if not principal.admin:
        raise HTTPException(status_code=403, detail="Only workspace admins can assign coaching actions")
    with store.connect(database_url(Settings.from_env())) as conn:
        evidence = conn.execute(
            "SELECT c.external_id AS call_name, s.start_s, s.speaker, s.text FROM calls c "
            "JOIN segments s ON s.call_id = c.id WHERE c.org_id = %s AND c.id = %s "
            "AND c.status = 'done' AND s.idx = %s",
            (principal.org_id, call_id, body.segment_idx),
        ).fetchone()
        if not evidence:
            raise HTTPException(status_code=404, detail="Call evidence not found")
        assignee = body.assignee.lower()
        if not store.workspace_member_role(conn, principal.org_id, assignee):
            raise HTTPException(status_code=422, detail="Choose an active member of this workspace")
        row = conn.execute(
            "INSERT INTO coaching_actions (org_id, call_id, segment_idx, evidence_start_s, evidence_speaker, "
            "evidence_text, instruction, assignee, due_on, created_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (principal.org_id, call_id, body.segment_idx, evidence["start_s"], evidence["speaker"],
             evidence["text"], body.instruction, assignee, body.due_on, principal.actor),
        ).fetchone()
        store.audit(conn, principal.org_id, principal.actor, "coaching.assign", str(row["id"]),
                    {"call_id": str(call_id), "segment_idx": body.segment_idx})
    return public_action({**row, "call_name": evidence["call_name"], "evidence_available": True}, principal)


@router.patch("/coaching-actions/{action_id}")
def update_action(action_id: UUID, body: StatusChange, principal: Principal = Depends(require_workspace)) -> dict:
    with store.connect(database_url(Settings.from_env())) as conn:
        current = conn.execute(
            "SELECT a.*, c.external_id AS call_name, " + EVIDENCE_CHECK + "FROM coaching_actions a JOIN calls c "
            "ON c.id = a.call_id AND c.org_id = a.org_id "
            "WHERE a.org_id = %s AND a.id = %s AND (%s OR %s = 'user:' || a.assignee) FOR UPDATE OF a",
            (principal.org_id, action_id, principal.admin, principal.subject),
        ).fetchone()
        if not current:
            raise HTTPException(status_code=404, detail="Coaching action not found")
        output = public_action(current, principal)
        if body.action == "acknowledge":
            if principal.subject != f"user:{current['assignee']}":
                raise HTTPException(status_code=403, detail="Only the assignee can acknowledge this action")
            if not output["can_acknowledge"]:
                return output
            updated = conn.execute("UPDATE coaching_actions SET acknowledged_at = now() WHERE org_id = %s AND id = %s RETURNING *",
                                   (principal.org_id, action_id)).fetchone()
        else:
            if not principal.admin:
                raise HTTPException(status_code=403, detail="Only workspace admins can complete coaching actions")
            if current["completed_at"]:
                return output
            if not output["can_complete"]:
                raise HTTPException(status_code=409, detail="Wait for the assignee to acknowledge this action")
            updated = conn.execute(
                "UPDATE coaching_actions SET completed_at = now(), completed_by = %s WHERE org_id = %s AND id = %s RETURNING *",
                (principal.actor, principal.org_id, action_id),
            ).fetchone()
        store.audit(conn, principal.org_id, principal.actor, f"coaching.{body.action}", str(action_id))
    return public_action({**updated, "call_name": current["call_name"], "evidence_available": current["evidence_available"]}, principal)
