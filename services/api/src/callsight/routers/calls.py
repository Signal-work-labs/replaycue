"""Call analysis, upload, retrieval, comments, export, and re-analysis endpoints."""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import replace
from datetime import date
from pathlib import PurePath
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from .. import auth, followup, hubspot, recordings, retention, store, trackers
from ..auth import Principal
from ..config import Settings
from ..deps import database_url, hubspot_token, require_admin, require_export, require_ingest, require_key, require_read, require_workspace
from ..models import Transcript, UNVERIFIED_SPEAKER
from ..recordings import AUDIO_TYPES
from ..review_cues import review_cues
from ..schemas import AnalyzeRequest, CallDeal, CommentIn, PlaybookReviewUpdate, SpeakerUpdate
from ..service import analyze_text_with_transcript, analyze_transcript

router = APIRouter(prefix="/v1", tags=["calls"])
log = logging.getLogger("callsight.api")

CSV_COLUMNS = [
    "call_id",
    "call_name",
    "created_at",
    "source",
    "status",
    "duration_s",
    "severity",
    "kind",
    "title",
    "detail",
    "evidence_time",
    "evidence_speaker",
    "evidence_quote",
    "transcription_status",
    "unclear_audio_intervals",
]


def _csv_cell(value) -> str:
    """Spreadsheet-safe text: a cell starting with = + - @ would run as a formula in Excel/Sheets."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@router.post("/analyze")
def analyze_call(request: AnalyzeRequest, http: Request) -> dict:
    """Analyze a transcript. With a database configured, an API key is required and the call is stored."""
    settings = Settings.from_env()
    principal = require_ingest(require_key(http)) if settings.database_url else None
    competitors = list(request.competitors)
    if principal is not None:
        with store.connect(settings.database_url) as conn:
            competitors += store.org_competitors(conn, principal.org_id)
            settings = auth.settings_for_org(conn, principal.org_id, settings, request.deal_stage)
    try:
        transcript, report = analyze_text_with_transcript(
            request.transcript, call_id=request.call_id, settings=settings, extra_competitors=competitors
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result = report.to_dict()
    if principal is not None:
        with store.connect(settings.database_url) as conn:
            result["id"] = store.save_call(conn, principal.org_id, transcript, report)
            store.audit(conn, principal.org_id, principal.actor, "call.create", str(result["id"]), {"source": "text"})
    return result


@router.post("/calls/upload", status_code=202)
def upload_call(
    file: UploadFile = File(...),
    call_id: str = Form("upload"),
    recording_language: str = Form("", max_length=16),
    rep_name: str = Form("", max_length=40),
    customer_name: str = Form("", max_length=40),
    rep_channel: Literal["left", "right"] = Form("left"),
    principal: Principal = Depends(require_ingest),
) -> dict:
    """Store a recording and queue it for transcription and analysis by the worker.
    Legacy stereo providers accept channel names. The native transcription-only release
    ignores them: speaker identities are unverified until a separately qualified release."""
    from .. import api as _api

    settings = Settings.from_env()
    if settings.native_release_profile and recording_language != "en":
        raise HTTPException(status_code=422, detail="Confirm the recording is English-only. For Hindi, mixed-language or unknown audio, provide a transcript instead.")
    rep_name, customer_name = rep_name.strip(), customer_name.strip()
    if settings.asr_provider != "native_ct2_full" and rep_name and rep_name == customer_name:
        raise HTTPException(status_code=422, detail="The rep and the customer need different names")
    rep_label, customer_label = ("Speaker 1", "Speaker 2") if rep_channel == "left" else ("Speaker 2", "Speaker 1")
    names = {label: name for label, name in ((rep_label, rep_name), (customer_label, customer_name)) if name}
    if not settings.s3_endpoint:
        raise HTTPException(status_code=503, detail="Audio upload is disabled: CALLSIGHT_S3_ENDPOINT is not set")
    ext = PurePath(file.filename or "").suffix.lower()
    if ext not in AUDIO_TYPES:
        raise HTTPException(status_code=415, detail=f"Unsupported file type; expected one of {sorted(AUDIO_TYPES)}")
    if not file.size:
        raise HTTPException(status_code=422, detail="Empty file")
    max_upload = _api.MAX_UPLOAD_BYTES
    if file.size > max_upload:
        raise HTTPException(status_code=413, detail=f"File larger than {max_upload // 2**20} MB")

    new_id = uuid4()
    key = f"{new_id}/recording{ext}"  # never the client's filename: it is untrusted
    # Object first, row second: a failed insert leaves only an orphan object, never a job without audio.
    recordings.put(settings, key, file.file, file.size, AUDIO_TYPES[ext])
    with store.connect(database_url(settings)) as conn:
        store.create_queued_call(
            conn,
            principal.org_id,
            new_id,
            call_id,
            key,
            speaker_names=None if settings.asr_provider == "native_ct2_full" else names or None,
            rep_speaker=None if settings.asr_provider == "native_ct2_full" else rep_name or rep_label,
        )
        evidence = {"source": "audio"}
        if settings.native_release_profile:
            evidence["native_release_profile"] = settings.native_release_profile
        store.audit(conn, principal.org_id, principal.actor, "call.create", str(new_id), evidence)
    return {"id": new_id, "status": "queued"}


@router.put("/calls/{call_id}/deal")
def set_call_deal(call_id: UUID, body: CallDeal, principal: Principal = Depends(require_workspace)) -> dict:
    """Link a call to a deal. For a HubSpot deal, the call's summary is logged as a note on it; if that
    fails the link still stands and `crm_note` says why."""
    settings = Settings.from_env()
    db_url = database_url(settings)
    with store.connect(db_url) as conn:
        deal = store.link_call_to_deal(conn, principal.org_id, call_id, body.deal_id, principal.actor)
        if deal is None:
            raise HTTPException(status_code=404, detail="Call or deal not found")
        token = hubspot_token(conn, settings, principal.org_id) if deal.get("source") == "hubspot" else None
        call = store.get_call(conn, principal.org_id, call_id) if token else None
    result: dict = {"deal": deal or None, "crm_note": None}
    if token and call:
        score = (call.get("stats") or {}).get("score")
        text = "\n".join(
            filter(
                None,
                [
                    f"Call analyzed by ReplayCue: {call['call_id'] or call_id}",
                    call["summary"],
                    f"Call score: {score}/100" if score is not None else None,
                    f"{settings.public_url}/#/calls/{call_id}",
                ],
            )
        )
        try:
            note = hubspot.add_note(token, deal["crm_ref"], text, call["created_at"])
            with store.connect(db_url) as conn:
                store.set_crm_note(conn, call_id, note)
            result["crm_note"] = "logged"
        except (hubspot.HubSpotError, httpx.HTTPError, KeyError) as exc:
            log.warning("HubSpot note failed for call %s: %s", call_id, exc)
            result["crm_note"] = f"failed: {exc}"
    return result


@router.get("/calls/{call_id}/recording")
def get_recording(
    call_id: UUID,
    request: Request,
    org: UUID | None = None,
    by: str | None = None,
    expires: int | None = None,
    sig: str | None = None,
):
    """Stream the stored recording. Authorized by an API key, or by the signed link that
    GET /v1/calls/{id} returns (audio players cannot send headers). Supports Range requests."""
    settings = Settings.from_env()
    if sig is not None:
        valid = org is not None and by is not None and expires is not None and auth.verify_recording(
            call_id, org, by, expires, sig, settings.secret_key
        )
        if not valid:
            raise HTTPException(status_code=401, detail="Invalid or expired recording link")
        with store.connect(database_url(settings)) as conn:
            credential, _, identifier = by.partition(":")
            try:
                subject_id = UUID(identifier)
            except ValueError:
                raise HTTPException(status_code=401, detail="Invalid recording link") from None
            principal = auth.principal_for_key_id(conn, org, subject_id) if credential == "api-key" else None
        if principal is None or principal.org_id != org:
            raise HTTPException(status_code=401, detail="Recording access has expired or been revoked")
        require_read(principal)
    else:
        principal = require_read(require_key(request))
    with store.connect(database_url(settings)) as conn:
        key = store.recording_key(conn, principal.org_id, call_id)
    if not key or not settings.s3_endpoint:
        raise HTTPException(status_code=404, detail="No recording for this call")
    total = recordings.size(settings, key)
    try:
        span = recordings.parse_range(request.headers.get("range"), total)
    except ValueError:
        raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{total}"}) from None
    start, end = span or (0, total - 1)
    if start == 0:  # players fetch many ranges while seeking; log the first one only
        with store.connect(settings.database_url) as conn:
            store.audit(conn, principal.org_id, principal.actor, "recording.read", str(call_id), {"signed_link": sig is not None})
    obj = recordings.open_stream(settings, key, offset=start, length=end - start + 1)

    def chunks():
        try:
            yield from obj.stream(1 << 16)
        finally:
            obj.close()
            obj.release_conn()

    headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "Cache-Control": "private, no-store"}
    if span:
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
    media = AUDIO_TYPES.get(PurePath(key).suffix, "application/octet-stream")
    return StreamingResponse(chunks(), status_code=206 if span else 200, media_type=media, headers=headers)


@router.get("/calls")
def list_calls(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    q: str | None = Query(None, max_length=200, description="Match the call name or anything said in it"),
    status: Literal["queued", "processing", "done", "failed"] | None = None,
    source: str | None = Query(None, max_length=40),
    rep: str | None = Query(None, max_length=200),
    from_date: date | None = None,
    to_date: date | None = None,
    severity: Literal["high", "medium", "low", "info"] | None = None,
    tracker: str | None = Query(None, max_length=100),
    principal: Principal = Depends(require_read),
) -> list[dict]:
    """List calls for the caller's organization."""
    with store.connect(database_url(Settings.from_env())) as conn:
        tracker_pattern = None
        if tracker:
            config = next((item for item in store.org_trackers(conn, principal.org_id)
                           if item["name"].casefold() == tracker.casefold()), None)
            if config is None:
                return []
            tracker_pattern = trackers.sql_pattern(config["phrases"])
        return store.list_calls(
            conn, principal.org_id, limit, offset, query=(q or "").strip() or None, status=status,
            source=source, rep=rep, from_date=from_date.isoformat() if from_date else None,
            to_date=to_date.isoformat() if to_date else None, severity=severity, tracker_pattern=tracker_pattern,
        )


@router.get("/calls/{call_id}")
def get_call(call_id: UUID, principal: Principal = Depends(require_read), response: Response = None) -> dict:
    """Return authorized call details without allowing a cache to retain transcript evidence."""
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    settings = Settings.from_env()
    with store.connect(database_url(settings)) as conn:
        call = store.get_call(conn, principal.org_id, call_id)
        if call is None:
            raise HTTPException(status_code=404, detail="Call not found")
        call["trackers"] = trackers.matches(store.org_trackers(conn, principal.org_id), call["segments"])
        store.audit(conn, principal.org_id, principal.actor, "call.read", str(call_id))
    # Read-only cues derive from this exact authorized transcript snapshot, not
    # previously generated sales insights or speaker labels.
    call["review_cues"] = review_cues(call["segments"]) if call["status"] == "done" else None
    call["recording_link"] = None
    if call["has_recording"]:
        if principal.session_id:
            call["recording_link"] = f"/v1/calls/{call_id}/recording"
        elif principal.key_id:
            call["recording_link"] = auth.sign_recording(
                call_id, principal.org_id, principal.subject, settings.secret_key,
            )
    return call


@router.put("/calls/{call_id}/playbook-reviews/{criterion_key}")
def review_playbook_criterion(
    call_id: UUID,
    criterion_key: str,
    body: PlaybookReviewUpdate,
    principal: Principal = Depends(require_admin),
) -> dict:
    """Managers can correct one criterion for the exact playbook version scored on this call."""
    with store.connect(database_url(Settings.from_env())) as conn:
        call = store.get_call(conn, principal.org_id, call_id)
        if call is None:
            raise HTTPException(status_code=404, detail="Call not found")
        evaluation = (call.get("stats") or {}).get("playbook") or {}
        version = evaluation.get("version")
        if not version:
            raise HTTPException(status_code=409, detail="This call has no playbook evaluation")
        if body.version != version:
            raise HTTPException(status_code=409, detail="The playbook version changed; reload the call before reviewing")
        criteria = evaluation.get("rubric") or []
        if criterion_key not in {item.get("key") for item in criteria}:
            raise HTTPException(status_code=404, detail="Criterion not found on this call")
        if body.rating is None:
            store.delete_call_playbook_review(conn, principal.org_id, call_id, version, criterion_key)
            store.audit(conn, principal.org_id, principal.actor, "call.playbook_review_remove", str(call_id),
                        {"criterion": criterion_key, "version": version})
            return Response(status_code=204)
        review = store.save_call_playbook_review(
            conn, principal.org_id, call_id, version, criterion_key, body.rating, body.note.strip(), principal.actor,
        )
        store.audit(conn, principal.org_id, principal.actor, "call.playbook_review", str(call_id),
                    {"criterion": criterion_key, "rating": body.rating, "version": version})
    return review


@router.get("/calls/{call_id}/follow-up")
def follow_up(call_id: UUID, principal: Principal = Depends(require_workspace)) -> dict:
    """A follow-up email draft for the rep: written by the LLM when configured, else from the insights."""
    settings = Settings.from_env()
    with store.connect(database_url(settings)) as conn:
        call = store.get_call(conn, principal.org_id, call_id)
        if call is not None:
            settings = auth.settings_for_org(conn, principal.org_id, settings)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    if call.get("speaker_attribution") == "unverified":
        raise HTTPException(status_code=409, detail="Speaker identities are unverified; follow-up drafting is unavailable")
    return followup.draft(call, settings)


@router.post("/calls/{call_id}/comments", status_code=201)
def add_comment(call_id: UUID, body: CommentIn, principal: Principal = Depends(require_workspace)) -> dict:
    """Comment on one line of a call, e.g. coaching from a manager."""
    with store.connect(database_url(Settings.from_env())) as conn:
        comment = store.add_comment(
            conn, principal.org_id, call_id, body.segment_id, principal.actor, principal.subject, body.body,
        )
    if comment is None:
        raise HTTPException(status_code=404, detail="Call or line not found")
    return comment


@router.delete("/calls/{call_id}/comments/{comment_id}", status_code=204)
def delete_comment(call_id: UUID, comment_id: UUID, principal: Principal = Depends(require_workspace)) -> None:
    """Delete a comment: your own, or anyone's if you are an admin."""
    with store.connect(database_url(Settings.from_env())) as conn:
        done = store.delete_comment(
            conn, principal.org_id, call_id, comment_id, principal.actor, principal.subject, principal.admin,
        )
    if done is None:
        raise HTTPException(status_code=404, detail="Comment not found")
    if not done:
        raise HTTPException(status_code=403, detail="Only the author or an administrator can delete this comment")


@router.delete("/calls/{call_id}", status_code=204)
def delete_call(call_id: UUID, principal: Principal = Depends(require_admin)) -> None:
    """Delete a call, its transcript, insights and recording. The audit log keeps a record that it happened."""
    if not retention.delete_call(Settings.from_env(), principal.org_id, call_id, principal.actor):
        raise HTTPException(status_code=404, detail="Call not found")


def _reanalyze(call_id: UUID, principal: Principal, update: SpeakerUpdate | None = None) -> dict:
    """Re-run analysis on a stored call with the org's current settings, optionally renaming speakers."""
    settings = Settings.from_env()
    db_url = database_url(settings)
    with store.connect(db_url) as conn:
        loaded = store.load_transcript(conn, principal.org_id, call_id)
        competitors = store.org_competitors(conn, principal.org_id)
        deal_stage = store.call_deal_stage(conn, principal.org_id, call_id)
        settings = auth.settings_for_org(conn, principal.org_id, settings, deal_stage)
    if loaded is None:
        raise HTTPException(status_code=404, detail="Call not found")
    transcript, row = loaded
    if row["status"] != "done":
        raise HTTPException(status_code=409, detail="Only finished calls can be re-analyzed")
    rep = None if transcript.speaker_attribution_unverified else row["rep_speaker"]
    if update is not None:
        if transcript.speaker_attribution_unverified or UNVERIFIED_SPEAKER in update.names.values():
            raise HTTPException(status_code=409, detail="Speaker identities are unverified; speaker editing is unavailable")
        unknown = set(update.names) - set(transcript.speakers)
        if unknown:
            raise HTTPException(status_code=422, detail=f"Not speakers on this call: {sorted(unknown)}")
        renamed = [update.names.get(s, s) for s in transcript.speakers]
        if len(set(renamed)) != len(renamed):
            raise HTTPException(status_code=422, detail="Two speakers would end up with the same name")
        transcript = replace(
            transcript,
            segments=[replace(s, speaker=update.names.get(s.speaker, s.speaker)) for s in transcript.segments],
        )
        rep = update.names.get(rep, rep) if update.rep is None else update.rep
        if rep is not None and rep not in renamed:
            raise HTTPException(status_code=422, detail=f"The rep must be one of {renamed}")
    report = analyze_transcript(transcript, settings=settings, extra_competitors=competitors, rep_speaker=rep)
    with store.connect(db_url) as conn:
        store.replace_analysis(conn, call_id, transcript, report, rep)
        action = "call.speakers" if update is not None else "call.reanalyze"
        details = {"names": update.names, "rep": rep} if update is not None else {}
        store.audit(conn, principal.org_id, principal.actor, action, str(call_id), details)
    return get_call(call_id, principal)


def _drain_reanalysis(org_id: UUID) -> None:
    """Background task: re-analyze the org's marked calls one at a time until none are left."""
    settings = Settings.from_env()
    while True:
        with store.connect(settings.database_url) as conn:
            call_id = store.claim_reanalysis(conn, org_id)
            competitors = store.org_competitors(conn, org_id)
        if call_id is None:
            return
        try:
            with store.connect(settings.database_url) as conn:
                loaded = store.load_transcript(conn, org_id, call_id)
                deal_stage = store.call_deal_stage(conn, org_id, call_id)
                org_settings = auth.settings_for_org(conn, org_id, settings, deal_stage)
            if loaded is None or loaded[1]["status"] != "done":
                continue  # deleted or no longer finished since it was marked
            transcript, row = loaded
            report = analyze_transcript(
                transcript, settings=org_settings, extra_competitors=competitors, rep_speaker=row["rep_speaker"]
            )
            with store.connect(settings.database_url) as conn:
                store.replace_analysis(conn, call_id, transcript, report,
                                       None if transcript.speaker_attribution_unverified else row["rep_speaker"])
        except Exception:  # one bad call must not stop the rest
            log.exception("bulk re-analysis failed for call %s", call_id)


@router.post("/reanalysis", status_code=202)
def reanalyze_all(background: BackgroundTasks, principal: Principal = Depends(require_admin)) -> dict:
    """Re-analyze every finished call with the current settings, in the background. Poll GET for progress."""
    with store.connect(database_url(Settings.from_env())) as conn:
        marked = store.request_reanalysis(conn, principal.org_id)
        store.audit(conn, principal.org_id, principal.actor, "calls.reanalyze_all", None, {"calls": marked})
    background.add_task(_drain_reanalysis, principal.org_id)
    return {"marked": marked, "pending": marked}


@router.get("/reanalysis")
def reanalysis_progress(principal: Principal = Depends(require_admin)) -> dict:
    """Return how many calls are still waiting for bulk re-analysis."""
    with store.connect(database_url(Settings.from_env())) as conn:
        return {"pending": store.pending_reanalysis(conn, principal.org_id)}


@router.get("/export/calls.csv")
def export_calls(
    q: str | None = Query(None, max_length=200),
    status: Literal["queued", "processing", "done", "failed"] | None = None,
    days: int | None = Query(None, ge=1, le=3650),
    source: str | None = Query(None, max_length=40),
    rep: str | None = Query(None, max_length=200),
    from_date: date | None = None,
    to_date: date | None = None,
    severity: Literal["high", "medium", "low", "info"] | None = None,
    tracker: str | None = Query(None, max_length=100),
    principal: Principal = Depends(require_export),
):
    """Calls and their insights as CSV, one row per insight; same filters as the call list."""
    with store.connect(database_url(Settings.from_env())) as conn:
        tracker_pattern = None
        if tracker:
            config = next((item for item in store.org_trackers(conn, principal.org_id)
                           if item["name"].casefold() == tracker.casefold()), None)
            if config is None:
                rows = []
            else:
                tracker_pattern = trackers.sql_pattern(config["phrases"])
                rows = store.export_rows(
                    conn, principal.org_id, (q or "").strip() or None, status, days, source, rep,
                    from_date.isoformat() if from_date else None, to_date.isoformat() if to_date else None,
                    severity, tracker_pattern,
                )
        else:
            rows = store.export_rows(
                conn, principal.org_id, (q or "").strip() or None, status, days, source, rep,
                from_date.isoformat() if from_date else None, to_date.isoformat() if to_date else None,
                severity, tracker_pattern,
            )
        store.audit(
            conn,
            principal.org_id,
            principal.actor,
            "calls.export",
            None,
            {"rows": len(rows), "q": q, "status": status, "days": days, "source": source, "rep": rep,
             "from_date": from_date.isoformat() if from_date else None,
             "to_date": to_date.isoformat() if to_date else None, "severity": severity, "tracker": tracker},
        )
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for r in rows:
        ev = r["evidence"] or []
        writer.writerow(
            [
                _csv_cell(v)
                for v in (
                    r["id"],
                    r["external_id"],
                    r["created_at"].isoformat(),
                    r["source"],
                    r["status"],
                    r["duration_s"],
                    r["severity"],
                    r["kind"],
                    r["title"],
                    r["detail"],
                    "; ".join(f"{int(e['start_s']) // 60:02d}:{int(e['start_s']) % 60:02d}" for e in ev),
                    "; ".join(e["speaker"] for e in ev),
                    " | ".join(e["quote"] for e in ev),
                    r.get("transcription_status"),
                    "; ".join(f"{g['start_s']:.3f}-{g['end_s']:.3f}s unclear audio" for g in (r.get("unclear_audio") or [])),
                )
            ]
        )
    return Response(
        out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="callsight-calls.csv"'},
    )


@router.post("/calls/{call_id}/reanalyze")
def reanalyze_call(call_id: UUID, principal: Principal = Depends(require_workspace)) -> dict:
    """Re-run analysis with the current settings (competitor lists, rules, LLM). Returns the updated call."""
    return _reanalyze(call_id, principal)


@router.put("/calls/{call_id}/speakers")
def update_speakers(call_id: UUID, body: SpeakerUpdate, principal: Principal = Depends(require_workspace)) -> dict:
    """Rename speakers and/or say who the rep is, then re-analyze. Returns the updated call."""
    return _reanalyze(call_id, principal, body)
