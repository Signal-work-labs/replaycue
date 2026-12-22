"""Import history, retries, and authenticated connector delivery rejections."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import store
from ..auth import Principal
from ..config import Settings
from ..deps import database_url, require_workspace

router = APIRouter(prefix="/v1", tags=["imports"])


@router.get("/imports")
def list_imports(
    status: Literal["queued", "processing", "done", "failed"] | None = None,
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_workspace),
) -> dict:
    with store.connect(database_url(Settings.from_env())) as conn:
        rows = store.list_imports(conn, principal.org_id, status, limit + 1, offset)
    return {"imports": rows[:limit], "has_more": len(rows) > limit}


@router.get("/imports/rejected-connectors")
def rejected_connectors(
    limit: int = Query(25, ge=1, le=100),
    principal: Principal = Depends(require_workspace),
) -> list[dict]:
    """List recent authenticated connector deliveries rejected before creating a call."""
    with store.connect(database_url(Settings.from_env())) as conn:
        return store.list_connector_import_rejections(conn, principal.org_id, limit)


@router.get("/imports/{call_id}/history")
def import_history(call_id: UUID, principal: Principal = Depends(require_workspace)) -> dict:
    with store.connect(database_url(Settings.from_env())) as conn:
        history = store.import_history(conn, principal.org_id, call_id)
    if history is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return history


@router.post("/imports/{call_id}/retry", status_code=202)
def retry_import(call_id: UUID, principal: Principal = Depends(require_workspace)) -> dict:
    with store.connect(database_url(Settings.from_env())) as conn:
        if not store.retry_import(conn, principal.org_id, call_id):
            current = conn.execute(
                "SELECT source, status, import_failure_code, recording_key IS NOT NULL AS has_recording "
                "FROM calls WHERE id = %s AND org_id = %s", (call_id, principal.org_id)
            ).fetchone()
            if current is None:
                raise HTTPException(status_code=404, detail="Import not found")
            if (current["source"] == "zoom" and current["status"] == "failed"
                    and current["import_failure_code"] == "source_unavailable" and not current["has_recording"]):
                raise HTTPException(status_code=409, detail="Zoom must provide a fresh source. Retrying this download will not help.")
            raise HTTPException(status_code=409, detail="Only failed imports with an audio or transcript source can be retried")
        store.audit(conn, principal.org_id, principal.actor, "call.import_retry", str(call_id))
    return {"id": call_id, "status": "queued"}
