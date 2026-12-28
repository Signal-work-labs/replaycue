"""Inbound webhooks and external connector setup (Zoom, Google Meet, HubSpot)."""

from __future__ import annotations

import hashlib
from urllib.parse import quote, urlsplit
from pathlib import PurePath
from uuid import UUID, uuid4

import httpx
from psycopg.errors import UniqueViolation
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from .. import auth, hubspot, meet, remote, store
from ..auth import Principal
from ..config import Settings
from ..connectors import Unauthorized
from ..deps import database_url, hubspot_token, require_admin, require_workspace
from ..registry import available, create, load_builtins
from ..schemas import ConnectorSecret
from ..service import analyze_text_with_transcript

router = APIRouter(prefix="/v1", tags=["connectors"])
MAX_WEBHOOK_BYTES = 2 * 1024 * 1024


async def _read_webhook_body(request: Request) -> bytes:
    size = request.headers.get("content-length")
    if size and size.isascii() and size.isdecimal() and (len(size) > 10 or int(size) > MAX_WEBHOOK_BYTES):
        raise HTTPException(status_code=413, detail="Webhook body exceeds 2 MB")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_WEBHOOK_BYTES:
            raise HTTPException(status_code=413, detail="Webhook body exceeds 2 MB")
        body.extend(chunk)
    return bytes(body)


def _prior_delivery(conn, org_id: UUID, name: str, source_ref: str) -> dict | None:
    row = conn.execute(
        "SELECT id, status FROM calls WHERE org_id = %s AND source = %s AND source_ref = %s",
        (org_id, name, source_ref),
    ).fetchone()
    return {"id": row["id"], "status": row["status"]} if row else None


def _retry_result(db_url: str, org_id: UUID, name: str, source_ref: str, exc: UniqueViolation) -> dict:
    if exc.diag.constraint_name != "calls_source_ref":
        raise exc
    with store.connect(db_url) as conn:
        prior = _prior_delivery(conn, org_id, name, source_ref)
    if prior is None:
        raise exc
    return prior


@router.post("/orgs/{org_id}/connectors/{name}/webhook")
async def connector_webhook(org_id: UUID, name: str, request: Request) -> dict:
    """Inbound calls from other systems, signed with the org's webhook secret
    (`python -m callsight.admin webhook-secret`). Transcripts are analyzed now; recording URLs are queued."""
    settings = Settings.from_env()
    db_url = database_url(settings)
    load_builtins()
    if name not in available("connector"):
        raise HTTPException(status_code=404, detail=f"Unknown connector '{name}'")
    with store.connect(db_url) as conn:
        secret = store.connector_secret(conn, org_id, name)
        competitors = store.org_competitors(conn, org_id)
        settings = auth.settings_for_org(conn, org_id, settings)
    if secret is None:
        raise HTTPException(status_code=404, detail=f"Unknown organization, or the {name} connector is not set up")
    body = await _read_webhook_body(request)
    try:
        inbound = create("connector", name, secret=secret).parse(body, request.headers)
    except Unauthorized as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        with store.connect(db_url) as conn:
            store.record_connector_import_rejection(conn, org_id, name, "invalid_payload")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if inbound.reply is not None:
        return inbound.reply

    source_ref = inbound.source_ref or "webhook-sha256:" + hashlib.sha256(body).hexdigest()
    with store.connect(db_url) as conn:
        prior = _prior_delivery(conn, org_id, name, source_ref)
    actor = f"webhook:{name}"
    can_refresh = (name == "zoom" and prior is not None and prior["status"] == "failed"
                   and inbound.source_ref is not None and inbound.delivery_at_ms is not None)
    if prior is not None and not can_refresh:
        return prior
    if inbound.recording_url is not None:
        try:
            remote.check_url(inbound.recording_url)  # reject internal URLs now; the worker checks again
        except remote.UnsafeURL as exc:
            with store.connect(db_url) as conn:
                store.record_connector_import_rejection(conn, org_id, name, "unsafe_recording_url")
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Signed raw audio imports cannot attest to a recording's language.
        # Ready transcript imports are unaffected.
        parts = urlsplit(inbound.recording_url)
        extension = PurePath(parts.path).suffix.lower() or PurePath(parts.fragment).suffix.lower()
        if settings.native_release_profile and extension != ".vtt":
            with store.connect(db_url) as conn:
                store.audit(conn, org_id, actor, "call.import_language_unsupported", None, {"source": name})
            raise HTTPException(status_code=422, detail="Automatic recording import is unavailable for the English-only release. Provide a transcript or an explicitly declared recording.")
        if can_refresh:
            with store.connect(db_url) as conn:
                recovered_id = store.refresh_zoom_import(
                    conn, org_id, source_ref, inbound.delivery_at_ms, inbound.recording_url,
                )
                if recovered_id is not None:
                    store.audit(conn, org_id, actor, "call.import_source_refreshed", str(recovered_id), {"source": "zoom"})
                    return {"id": recovered_id, "status": "queued"}
                return _prior_delivery(conn, org_id, name, source_ref) or prior
        new_id = uuid4()
        try:
            with store.connect(db_url) as conn:
                store.create_queued_call(
                    conn, org_id, new_id, inbound.external_id, recording_url=inbound.recording_url,
                    source=name, source_ref=source_ref,
                    zoom_delivery_at_ms=inbound.delivery_at_ms if name == "zoom" else None,
                )
                store.audit(conn, org_id, actor, "call.create", str(new_id), {"source": name, "via": "recording_url"})
        except UniqueViolation as exc:
            return _retry_result(db_url, org_id, name, source_ref, exc)
        return {"id": new_id, "status": "queued"}
    try:
        transcript, report = analyze_text_with_transcript(
            inbound.transcript, call_id=inbound.external_id, settings=settings, extra_competitors=competitors
        )
    except ValueError as exc:
        with store.connect(db_url) as conn:
            store.record_connector_import_rejection(conn, org_id, name, "invalid_transcript")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        with store.connect(db_url) as conn:
            call_id = store.save_call(conn, org_id, transcript, report, source=name, source_ref=source_ref)
            store.audit(conn, org_id, actor, "call.create", str(call_id), {"source": name, "via": "transcript"})
    except UniqueViolation as exc:
        return _retry_result(db_url, org_id, name, source_ref, exc)
    return {"id": call_id, "status": "done"}


@router.get("/connectors")
def connectors_status(principal: Principal = Depends(require_workspace)) -> dict:
    """Configuration status for Zoom, Google Meet, and HubSpot."""
    settings = Settings.from_env()
    with store.connect(database_url(settings)) as conn:
        configured = store.configured_connectors(conn, principal.org_id)
        google = store.google_connections(conn, principal.org_id)
    return {
        "zoom": {
            "configured": "zoom" in configured,
            "webhook_url": f"{settings.public_url}/v1/orgs/{principal.org_id}/connectors/zoom/webhook",
        },
        "google_meet": {
            "configured": meet.configured(settings),
            "redirect_uri": meet.redirect_uri(settings),
            "connections": google,
        },
        "hubspot": {"configured": "hubspot" in configured},
    }


@router.put("/connectors/zoom", status_code=204)
def set_zoom_secret(body: ConnectorSecret, principal: Principal = Depends(require_admin)) -> Response:
    """The Secret Token from the Zoom app's Feature page; Zoom signs its webhooks with it."""
    with store.connect(database_url(Settings.from_env())) as conn:
        store.set_connector_secret(conn, principal.org_id, "zoom", body.secret.strip() or None, principal.actor)
    return Response(status_code=204)


@router.put("/connectors/hubspot", status_code=204)
def set_hubspot_token(body: ConnectorSecret, principal: Principal = Depends(require_admin)) -> Response:
    """A HubSpot private-app access token (checked with HubSpot, stored encrypted); empty removes it."""
    settings = Settings.from_env()
    token = body.secret.strip()
    if token:
        if not settings.secret_key:
            raise HTTPException(
                status_code=400, detail="Set CALLSIGHT_SECRET_KEY on the server first; it encrypts the token"
            )
        try:
            hubspot.check(token)
        except (hubspot.HubSpotError, httpx.HTTPError) as exc:
            raise HTTPException(status_code=400, detail=str(exc) or "Could not reach HubSpot") from exc
    with store.connect(database_url(settings)) as conn:
        stored = auth.cipher(settings).encrypt(token.encode()).decode() if token else None
        store.set_connector_secret(conn, principal.org_id, "hubspot", stored, principal.actor)
    return Response(status_code=204)


@router.post("/connectors/hubspot/sync")
def sync_hubspot(principal: Principal = Depends(require_admin)) -> dict:
    """Import or update every HubSpot deal now. Returns {"created": n, "updated": m}."""
    settings = Settings.from_env()
    with store.connect(database_url(settings)) as conn:
        token = hubspot_token(conn, settings, principal.org_id)
    if token is None:
        raise HTTPException(status_code=400, detail="HubSpot is not connected (or its token must be entered again)")
    try:
        deals = list(hubspot.deals(token))
    except (hubspot.HubSpotError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=str(exc) or "Could not reach HubSpot") from exc
    with store.connect(database_url(settings)) as conn:
        return store.upsert_crm_deals(conn, principal.org_id, "hubspot", deals, principal.actor)


@router.post("/connectors/google/connect")
def google_connect(principal: Principal = Depends(require_workspace)) -> dict:
    """Where to send the browser to connect the caller's Google account (the UI navigates there)."""
    settings = Settings.from_env()
    if not meet.configured(settings):
        raise HTTPException(status_code=404, detail="Google Meet is not configured on this server")
    return {"url": meet.authorize_url(settings, principal.org_id, principal.actor)}


@router.get("/connectors/google/callback", include_in_schema=False)
def google_callback(state: str = "", code: str = "", error: str = "") -> RedirectResponse:
    """Google sends the browser back here. No session is needed: the signed `state` says who asked."""
    settings = Settings.from_env()
    if not meet.configured(settings):
        raise HTTPException(status_code=404, detail="Google Meet is not configured on this server")
    if error or not code:
        return RedirectResponse(f"/#/settings?meet={quote('Google connection was cancelled.')}", status_code=303)
    try:
        meet.finish_connect(settings, code, state)
    except ValueError as exc:
        return RedirectResponse(f"/#/settings?meet={quote(str(exc))}", status_code=303)
    return RedirectResponse("/#/settings?meet=connected", status_code=303)


@router.delete("/connectors/google/{connection_id}", status_code=204)
def google_disconnect(connection_id: UUID, principal: Principal = Depends(require_workspace)) -> Response:
    """Disconnect a Google Meet account and revoke its refresh token."""
    settings = Settings.from_env()
    with store.connect(database_url(settings)) as conn:
        row = store.delete_google_connection(conn, principal.org_id, connection_id, principal.actor)
    if row is None:
        raise HTTPException(status_code=404, detail="No such connection")
    meet.revoke(settings, row["refresh_token"])
    return Response(status_code=204)
