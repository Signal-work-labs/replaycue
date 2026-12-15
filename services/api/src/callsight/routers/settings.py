"""Organization settings and access management endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from .. import auth, scorecard, store
from ..auth import Principal
from ..config import Settings
from ..deps import database_url, require_admin, require_workspace
from ..providers import gemini_llm
from ..playbooks import evaluate as evaluate_playbook
from ..schemas import (
    AdminGrant, GeminiSettingsIn, GeminiSettingsOut, KeyCreate, OrgSettings, PlaybookPreviewRequest,
    PlaybookUpdate, ScorecardUpdate, StagePlaybookUpdate,
)
from ..service import build_llm

router = APIRouter(prefix="/v1", tags=["settings"])


@router.get("/settings")
def get_settings(principal: Principal = Depends(require_workspace)) -> OrgSettings:
    """This organization's settings."""
    with store.connect(database_url(Settings.from_env())) as conn:
        return OrgSettings(
            competitors=list(store.org_competitors(conn, principal.org_id)),
            trackers=store.org_trackers(conn, principal.org_id),
        )


@router.put("/settings")
def put_settings(body: OrgSettings, principal: Principal = Depends(require_workspace)) -> OrgSettings:
    """Replace the settings sent; ones left out are kept. Competitors apply to calls analyzed from now
    on; trackers apply at once, to every call."""
    changes: dict = {}
    with store.connect(database_url(Settings.from_env())) as conn:
        if body.competitors is not None:
            changes["competitors"] = list(dict.fromkeys(body.competitors))  # keep order, drop duplicates
            store.set_org_competitors(conn, principal.org_id, changes["competitors"])
        if body.trackers is not None:
            names = [t.name.lower() for t in body.trackers]
            if len(set(names)) != len(names):
                raise HTTPException(status_code=422, detail="Tracker names must be unique")
            changes["trackers"] = [{"name": t.name, "phrases": list(dict.fromkeys(t.phrases))} for t in body.trackers]
            store.set_org_trackers(conn, principal.org_id, changes["trackers"])
        store.audit(conn, principal.org_id, principal.actor, "settings.update", None, changes)
        return OrgSettings(
            competitors=list(store.org_competitors(conn, principal.org_id)),
            trackers=store.org_trackers(conn, principal.org_id),
        )


@router.get("/settings/scorecard")
def get_scorecard(principal: Principal = Depends(require_workspace)) -> dict:
    """Return the active coaching rubric and built-in defaults."""
    with store.connect(database_url(Settings.from_env())) as conn:
        return scorecard.rubric_settings(store.org_scorecard_weights(conn, principal.org_id))


@router.put("/settings/scorecard")
def put_scorecard(body: ScorecardUpdate, principal: Principal = Depends(require_admin)) -> dict:
    """Change weights for future analysis and re-analysis in this workspace."""
    with store.connect(database_url(Settings.from_env())) as conn:
        store.set_org_scorecard_weights(conn, principal.org_id, body.weights)
        store.audit(conn, principal.org_id, principal.actor, "settings.scorecard", details={"weights": body.weights})
    return scorecard.rubric_settings(body.weights)


@router.get("/settings/playbook")
def get_playbook(principal: Principal = Depends(require_workspace)) -> dict | None:
    """Return this workspace's active custom playbook and current version number."""
    with store.connect(database_url(Settings.from_env())) as conn:
        return store.org_scorecard_playbook(conn, principal.org_id)


@router.put("/settings/playbook")
def put_playbook(body: PlaybookUpdate, principal: Principal = Depends(require_admin)) -> dict:
    """Publish a new playbook version. Calls already scored keep their embedded old snapshot."""
    with store.connect(database_url(Settings.from_env())) as conn:
        saved = store.set_org_scorecard_playbook(conn, principal.org_id, body.model_dump())
        store.audit(
            conn, principal.org_id, principal.actor, "settings.playbook",
            details={"name": saved["name"], "version": saved["version"],
                     "criteria": [item["key"] for item in saved["criteria"]]},
        )
    return saved


@router.delete("/settings/playbook", status_code=204)
def delete_playbook(principal: Principal = Depends(require_admin)) -> Response:
    """Disable the active playbook. Scored calls retain their historical result snapshots."""
    with store.connect(database_url(Settings.from_env())) as conn:
        version = store.clear_org_scorecard_playbook(conn, principal.org_id)
        store.audit(conn, principal.org_id, principal.actor, "settings.playbook_remove", details={"version": version})
    return Response(status_code=204)


@router.get("/settings/playbook/stages")
def get_stage_playbooks(principal: Principal = Depends(require_workspace)) -> list[dict]:
    """Return deal-stage playbooks, which take precedence over the workspace default."""
    with store.connect(database_url(Settings.from_env())) as conn:
        return store.org_stage_playbooks(conn, principal.org_id)


@router.put("/settings/playbook/stages")
def put_stage_playbook(body: StagePlaybookUpdate, principal: Principal = Depends(require_admin)) -> dict:
    """Publish a playbook for a deal stage; stage matching ignores case and surrounding spaces."""
    playbook = {"name": body.name, "criteria": [item.model_dump() for item in body.criteria]}
    with store.connect(database_url(Settings.from_env())) as conn:
        saved = store.set_org_stage_playbook(conn, principal.org_id, body.stage, playbook)
        store.audit(
            conn, principal.org_id, principal.actor, "settings.stage_playbook",
            details={"stage": saved["stage"], "name": saved["name"], "version": saved["version"]},
        )
    return saved


@router.delete("/settings/playbook/stages", status_code=204)
def delete_stage_playbook(stage: str, principal: Principal = Depends(require_admin)) -> Response:
    """Remove a stage override. Calls analyzed afterward use the workspace default."""
    with store.connect(database_url(Settings.from_env())) as conn:
        deleted = store.delete_org_stage_playbook(conn, principal.org_id, stage)
        if not deleted:
            raise HTTPException(status_code=404, detail="Stage playbook not found")
        store.audit(conn, principal.org_id, principal.actor, "settings.stage_playbook_remove", stage)
    return Response(status_code=204)


@router.post("/settings/playbook/preview")
def preview_playbook(body: PlaybookPreviewRequest, principal: Principal = Depends(require_admin)) -> dict:
    """Preview an unpublished playbook against one finished call without changing the call."""
    settings = Settings.from_env()
    with store.connect(database_url(settings)) as conn:
        loaded = store.load_transcript(conn, principal.org_id, body.call_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail="Call not found")
        transcript, call = loaded
        if call["status"] != "done":
            raise HTTPException(status_code=409, detail="Only finished calls can be used for a preview")
        settings = auth.settings_for_org(conn, principal.org_id, settings)
        version = store.org_scorecard_playbook_version(conn, principal.org_id) + 1
        store.audit(conn, principal.org_id, principal.actor, "settings.playbook_preview", str(body.call_id), {"version": version})
    result = evaluate_playbook(
        transcript,
        {"name": body.name, "version": version, "criteria": [item.model_dump() for item in body.criteria]},
        build_llm(settings),
    )
    return {"call_id": body.call_id, "playbook": result}


@router.get("/access")
def access(principal: Principal = Depends(require_workspace)) -> dict:
    """This organization's API keys, allowed sign-in domains, admins and recent sign-ins."""
    with store.connect(database_url(Settings.from_env())) as conn:
        return store.access_overview(conn, principal.org_id)


@router.post("/keys", status_code=201)
def create_key(body: KeyCreate, response: Response, principal: Principal = Depends(require_admin)) -> dict:
    """Admins: create an API key. The key is in this response only; just its hash is stored."""
    if body.admin and body.purpose != "workspace":
        raise HTTPException(status_code=422, detail="An admin key must have workspace access")
    response.headers["Cache-Control"] = "no-store"
    expires_at = auth.key_expiry(body.expires_in_days)
    with store.connect(database_url(Settings.from_env())) as conn:
        key, key_id = auth.add_key(
            conn, principal.org_id, body.name, body.admin, principal.actor,
            purpose=body.purpose, expires_at=expires_at,
        )
    return {
        "id": key_id, "name": body.name, "admin": body.admin, "key": key,
        "purpose": body.purpose, "expires_at": expires_at,
    }


@router.delete("/keys/{key_id}", status_code=204)
def revoke_key(key_id: UUID, principal: Principal = Depends(require_admin)) -> None:
    """Admins: revoke an API key at once. Revoking the key you are using signs you out."""
    with store.connect(database_url(Settings.from_env())) as conn:
        if auth.revoke_key_id(conn, principal.org_id, key_id, principal.actor) is None:
            raise HTTPException(status_code=404, detail="No such active key")


@router.delete("/domains/{domain}", status_code=204)
def remove_domain(domain: str, principal: Principal = Depends(require_admin)) -> None:
    """Admins: stop sign-in for one of this organization's domains. Adding a domain stays on the
    command line (allow-domain): a domain decides who joins, so the server operator grants it."""
    with store.connect(database_url(Settings.from_env())) as conn:
        if not auth.remove_org_domain(conn, principal.org_id, domain, principal.actor):
            raise HTTPException(status_code=404, detail="Not one of this organization's domains")


@router.post("/admins", status_code=201)
def grant_admin(body: AdminGrant, principal: Principal = Depends(require_admin)) -> dict:
    """Admins: make someone who signs in with SSO an admin of this organization."""
    try:
        email = auth.normalize_email(body.email)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    with store.connect(database_url(Settings.from_env())) as conn:
        auth.set_email_admin(conn, principal.org_id, email, True, principal.actor)
    return {"email": email}


@router.delete("/admins/{email}", status_code=204)
def revoke_admin(email: str, principal: Principal = Depends(require_admin)) -> None:
    """Admins: remove another person's admin role. You cannot remove your own, so an org that has
    a signed-in admin always keeps one."""
    try:
        email = auth.normalize_email(email)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="No such admin") from exc
    if principal.actor == f"user:{email}":
        raise HTTPException(status_code=400, detail="You cannot remove your own admin role")
    with store.connect(database_url(Settings.from_env())) as conn:
        if not auth.set_email_admin(conn, principal.org_id, email, False, principal.actor):
            raise HTTPException(status_code=404, detail="No such admin")


def _gemini_status(conn, org_id, settings: Settings) -> GeminiSettingsOut:
    cfg = store.org_gemini_config(conn, org_id)
    has_org_key = auth.decrypt_org_gemini_key(conn, settings, org_id) is not None
    env_configured = settings.llm_provider == "gemini" and bool(settings.gemini_api_key)
    return GeminiSettingsOut(
        configured=has_org_key,
        env_configured=env_configured,
        model=cfg.get("model") or settings.gemini_model,
        default_model=settings.gemini_model,
    )


@router.get("/settings/gemini")
def get_gemini_settings(principal: Principal = Depends(require_workspace)) -> GeminiSettingsOut:
    """Return non-secret Gemini LLM configuration status for this organization."""
    settings = Settings.from_env()
    with store.connect(database_url(settings)) as conn:
        return _gemini_status(conn, principal.org_id, settings)


@router.put("/settings/gemini")
def put_gemini_settings(body: GeminiSettingsIn, principal: Principal = Depends(require_admin)) -> GeminiSettingsOut:
    """Admins: set, update, or remove this organization's encrypted Gemini API key and model."""
    settings = Settings.from_env()
    db_url = database_url(settings)
    with store.connect(db_url) as conn:
        existing = store.org_gemini_config(conn, principal.org_id)

    next_model = existing["model"] if body.model is None else (body.model.strip() or None)
    next_enc = existing["api_key_enc"]
    if body.api_key is not None:
        raw_key = body.api_key.strip()
        if not raw_key:
            next_enc = None
        else:
            if not settings.secret_key:
                raise HTTPException(
                    status_code=400,
                    detail="Set CALLSIGHT_SECRET_KEY on the server first; it encrypts the key",
                )
            try:
                gemini_llm.check_key(raw_key, next_model or settings.gemini_model)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            next_enc = auth.cipher(settings).encrypt(raw_key.encode()).decode()

    with store.connect(db_url) as conn:
        store.set_org_gemini_config(conn, principal.org_id, next_enc, next_model, principal.actor)
        return _gemini_status(conn, principal.org_id, settings)
