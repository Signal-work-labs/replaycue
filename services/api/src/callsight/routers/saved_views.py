"""Workspace-shared call filters."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from .. import store
from ..auth import Principal
from ..config import Settings
from ..deps import database_url, require_admin, require_read
from ..schemas import SharedSavedViewCreate

router = APIRouter(prefix="/v1", tags=["saved views"])


@router.get("/saved-views")
def list_saved_views(response: Response, principal: Principal = Depends(require_read)) -> list[dict]:
    """List saved views shared with the current workspace."""
    response.headers["Cache-Control"] = "private, no-store"
    with store.connect(database_url(Settings.from_env())) as conn:
        return store.list_workspace_saved_views(conn, principal.org_id)


@router.post("/saved-views", status_code=201)
def create_saved_view(body: SharedSavedViewCreate, principal: Principal = Depends(require_admin)) -> dict:
    """Workspace admins can publish a call filter for every workspace member."""
    with store.connect(database_url(Settings.from_env())) as conn:
        view = store.create_workspace_saved_view(
            conn, principal.org_id, body.name, body.filters.model_dump(), principal.actor,
        )
    if view is None:
        raise HTTPException(status_code=409, detail="A workspace view already uses that name")
    return view


@router.delete("/saved-views/{view_id}", status_code=204)
def delete_saved_view(view_id: UUID, principal: Principal = Depends(require_admin)) -> None:
    """Workspace admins can remove an org-scoped saved view."""
    with store.connect(database_url(Settings.from_env())) as conn:
        if store.delete_workspace_saved_view(conn, principal.org_id, view_id, principal.actor) is None:
            raise HTTPException(status_code=404, detail="No such workspace view")
