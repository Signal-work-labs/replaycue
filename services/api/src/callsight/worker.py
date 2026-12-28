"""Background worker: transcribes and analyzes uploaded recordings. Run: python -m callsight.worker

Jobs are rows in `calls` with status 'queued'; several workers can run side by side
(claims use FOR UPDATE SKIP LOCKED).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4
import tempfile
import threading
import time
from pathlib import Path, PurePath
from urllib.parse import urlsplit

from . import auth, meet, recordings, remote, retention, store
from .config import Settings
from .models import Transcript, UNVERIFIED_SPEAKER
from .migrate import migrate
from .providers.asr_selection import create_worker_asr
from .providers.gemini_llm import gemini_embed
from .providers.ollama_llm import ollama_embed
from .providers.text_asr import vtt_to_text
from .registry import create, load_builtins
from .service import analyze_transcript

log = logging.getLogger("callsight.worker")
IDLE_SLEEP_S = 2.0
PURGE_EVERY_S = 3600
EMBED_BATCH = 64
EMBED_RETRY_S = 60  # wait this long after the embedding server fails before trying again
CLAIM_HEARTBEAT_S = 30.0


class LeaseLost(RuntimeError):
    pass


class JobLease:
    """A separate pooled connection refreshes the immutable attempt while ASR blocks."""

    def __init__(self, database_url: str, call_id: UUID, claimed_at: datetime):
        self.database_url, self.call_id, self.claimed_at = database_url, call_id, claimed_at
        self.stop = threading.Event()
        self.lost = threading.Event()
        self.thread = threading.Thread(target=self._run, name="call-lease", daemon=True)

    def _run(self) -> None:
        while not self.stop.wait(CLAIM_HEARTBEAT_S):
            try:
                with store.connect(self.database_url) as conn:
                    renewed = store.renew_job(conn, self.call_id, self.claimed_at)
                if not renewed:
                    self.lost.set()
                    return
            except Exception:
                # A transient DB outage is retried; every write still checks the
                # DB clock and immutable attempt token. Never log DB secrets.
                log.warning("could not renew claim for call %s; will retry", self.call_id)

    def check(self) -> None:
        if self.lost.is_set():
            raise LeaseLost("claim expired or was replaced")

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=35)



def process_one(settings: Settings, asr) -> bool:
    """Process the next job if there is one; returns False when the queue is empty."""
    # Connections are opened only around DB work: transcription can take many minutes.
    with store.connect(settings.database_url) as conn:
        job = store.claim_job(conn)
    if job is None:
        return False
    call_id = job["id"]
    claimed_at = job["claimed_at"]
    with JobLease(settings.database_url, call_id, claimed_at) as lease:
        return _process_claim(settings, asr, job, lease)


def _process_claim(settings: Settings, asr, job, lease: JobLease) -> bool:
    call_id, claimed_at = job["id"], job["claimed_at"]
    stage = "download"
    log.info("processing call %s", call_id)
    try:
        if settings.native_release_profile and not (
            not job["recording_key"] and _extension(job["recording_url"]) == ".vtt"
        ):
            stage = "language_not_declared"
            with store.connect(settings.database_url) as conn:
                declared = job["source"] == "audio" and job["recording_key"] and store.has_declared_native_profile(
                    conn, job["org_id"], call_id, settings.native_release_profile
                )
            if not declared:
                raise ValueError("This recording has no matching English-only declaration. Upload it again with an explicit declaration, or provide a transcript.")
            stage = "download"
        with tempfile.TemporaryDirectory() as tmp:
            if job["recording_key"]:
                path = f"{tmp}/recording{PurePath(job['recording_key']).suffix}"
                recordings.download(settings, job["recording_key"], path)
                stage = "transcription"
                transcript = asr.transcribe(path, job["external_id"])
            elif _extension(job["recording_url"]) == ".vtt":  # a connector handed over a ready transcript
                remote.fetch(job["recording_url"], f"{tmp}/transcript.vtt")
                stage = "transcription"
                text = vtt_to_text(Path(f"{tmp}/transcript.vtt").read_text(encoding="utf-8", errors="replace"))
                transcript = create("asr", "text").transcribe(text, job["external_id"])
            else:  # handed over by a connector as a URL: fetch it into storage first
                path = _fetch_into_storage(settings, call_id, claimed_at, job["recording_url"], tmp, lease)
                stage = "transcription"
                transcript = asr.transcribe(path, job["external_id"])
        lease.check()
        stage = "analysis"
        # Native V3 is approved for transcription, not speaker identification.
        # Preserve physical channel decoding and timestamps internally, but do not
        # publish automatic identities or map an unattributed recording to a rep.
        if getattr(asr, "name", None) == "native_ct2_full" and (
            job["recording_key"] or _extension(job["recording_url"]) != ".vtt"
        ):
            transcript = without_speaker_attribution(transcript)
        transcript, rep = name_speakers(transcript, job.get("speaker_names"), job.get("rep_speaker"))
        with store.connect(settings.database_url) as conn:
            competitors = store.org_competitors(conn, job["org_id"])
            deal_stage = store.call_deal_stage(conn, job["org_id"], call_id)
            call_settings = auth.settings_for_org(conn, job["org_id"], settings, deal_stage)
        report = analyze_transcript(transcript, settings=call_settings, extra_competitors=competitors, rep_speaker=rep)
        lease.check()
        with store.connect(settings.database_url) as conn:
            completed = store.complete_job(conn, call_id, claimed_at, transcript, report, rep)
        if completed:
            log.info("call %s done: %d segments, %d insights", call_id, len(transcript.segments), len(report.insights))
    except LeaseLost:
        log.info("discarded obsolete attempt for call %s", call_id)
    except Exception as exc:  # one bad recording must not stop the worker
        status = exc.status if isinstance(exc, remote.RemoteHTTPError) else None
        if stage == "download" and status in (401, 403, 404, 410):
            stage = "source_unavailable"
        if job.get("source") == "zoom" and stage in ("download", "source_unavailable"):
            message = ("Zoom could not authorize or locate the recording. A fresh source is required."
                       if stage == "source_unavailable" else "Could not download the recording from Zoom. Try again from Imports.")
            log.warning("Zoom download failed for call %s; provider status: %s", call_id, status or "unavailable")
        else:
            message = f"{type(exc).__name__}: {exc}"
            log.exception("call %s failed", call_id)
        # An obsolete attempt may never mark a newer attempt failed, even
        # when the DB was unreachable during a long inference.
        if not lease.lost.is_set():
            try:
                with store.connect(settings.database_url) as conn:
                    store.fail_job(conn, call_id, claimed_at, message, stage)
            except Exception:
                log.warning("could not record call %s failure; lease will expire", call_id)
    return True


def _embed_call(settings: Settings, call_id, embed_cfg: auth.EmbeddingConfig) -> bool:
    with store.connect(settings.database_url) as conn:
        rows = store.segments_to_embed(conn, call_id, embed_cfg.model)
    if not rows:
        return False
    for start in range(0, len(rows), EMBED_BATCH):
        batch = rows[start:start + EMBED_BATCH]
        texts = [r["text"] or "-" for r in batch]  # an empty line must not stall the queue
        if embed_cfg.provider == "gemini":
            vectors = gemini_embed(embed_cfg.api_key, embed_cfg.model, texts, task_type="RETRIEVAL_DOCUMENT")
        else:
            vectors = ollama_embed(settings.ollama_url, embed_cfg.model, texts)
        with store.connect(settings.database_url) as conn:
            store.save_embeddings(conn, call_id, embed_cfg.model, [(r["idx"], v) for r, v in zip(batch, vectors)])
    log.info("call %s: embedded %d lines for search (%s)", call_id, len(rows), embed_cfg.model)
    return True


def embed_one(settings: Settings) -> bool:
    """Embed the lines of one call that semantic search can't see yet; False when there is none."""
    server_cfg = auth.embedding_for_org(settings)
    if server_cfg is not None:
        with store.connect(settings.database_url) as conn:
            call_id = store.call_to_embed(conn, server_cfg.model)
        if call_id and _embed_call(settings, call_id, server_cfg):
            return True

    if settings.secret_key and settings.embed_provider != "none":
        with store.connect(settings.database_url) as conn:
            org_ids = store.orgs_with_gemini_key(conn)
        for org_id in org_ids:
            with store.connect(settings.database_url) as conn:
                org_key = auth.decrypt_org_gemini_key(conn, settings, org_id)
                embed_cfg = auth.embedding_for_org(settings, org_key)
                call_id = store.call_to_embed_for_org(conn, org_id, embed_cfg.model) if embed_cfg else None
            if call_id and embed_cfg and _embed_call(settings, call_id, embed_cfg):
                return True
    return False


def without_speaker_attribution(transcript: Transcript) -> Transcript:
    """Keep every text and timestamp; withhold channel-derived identity claims."""
    return replace(transcript, stereo=False, segments=[
        replace(segment, speaker=UNVERIFIED_SPEAKER) for segment in transcript.segments
    ])


def name_speakers(transcript: Transcript, names: dict[str, str] | None, rep: str | None
                  ) -> tuple[Transcript, str | None]:
    """Apply names given at upload. Only for stereo recordings: there the channels say who is who,
    while in mono "Speaker 1" is just whoever spoke first."""
    if transcript.speaker_attribution_unverified:
        return transcript, None
    if not names or not getattr(transcript, "stereo", False):
        return transcript, rep if rep in transcript.speakers else None
    segments = [replace(s, speaker=names.get(s.speaker, s.speaker)) for s in transcript.segments]
    renamed = replace(transcript, segments=segments)
    return renamed, rep if rep in renamed.speakers else None


def _extension(url: str) -> str:
    """The file type from the URL path, or from the fragment for links without one (see ZoomWebhook)."""
    parts = urlsplit(url)
    return PurePath(parts.path).suffix.lower() or PurePath(parts.fragment).suffix.lower()


def _fetch_into_storage(settings: Settings, call_id: UUID, claimed_at: datetime, url: str, tmp: str, lease: JobLease) -> str:
    ext = _extension(url)
    if ext not in recordings.AUDIO_TYPES:
        raise ValueError(f"recording_url must end in one of {sorted(recordings.AUDIO_TYPES)}")
    path = f"{tmp}/recording{ext}"
    remote.fetch(url, path)
    lease.check()
    # Each attempt writes a unique object. A worker that loses its claim
    # cannot overwrite the newer attempt's recording.
    key = f"{call_id}/recording-{uuid4().hex}{ext}"
    recordings.upload_file(settings, key, path, recordings.AUDIO_TYPES[ext])
    with store.connect(settings.database_url) as conn:
        accepted = store.set_recording_key(conn, call_id, claimed_at, key)
    if not accepted:
        # This exact object was never attached to a call. On uncertain DB
        # commit errors we deliberately do not delete it blindly.
        try:
            recordings.remove(settings, key)
        except Exception:
            log.warning("could not clean rejected recording attempt for call %s", call_id)
        raise LeaseLost("recording attempt no longer owns call")
    lease.check()
    return path


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    if not settings.database_url or not settings.s3_endpoint:
        raise SystemExit("worker needs CALLSIGHT_DATABASE_URL and CALLSIGHT_S3_ENDPOINT")
    migrate(settings.database_url)
    load_builtins()
    log.info("loading ASR provider %s", settings.asr_provider)
    asr = create_worker_asr(settings)
    if settings.diarization:
        log.info("speaker diarization for mono recordings: %s (%s)", settings.diarization, settings.diarization_model)
    log.info("worker ready")
    server_embed = auth.embedding_for_org(settings)
    if server_embed:
        log.info("semantic search: embedding transcripts with '%s' via %s", server_embed.model, server_embed.provider)
    if meet.configured(settings):
        log.info("Google Meet: importing transcripts every %ds", settings.meet_poll_s)
    next_purge = next_embed = next_meet = 0.0
    while True:
        if time.monotonic() >= next_purge:
            try:
                retention.purge_expired(settings)
            except Exception:  # a storage hiccup must not stop transcription
                log.exception("retention purge failed; retrying next round")
            next_purge = time.monotonic() + PURGE_EVERY_S
        if process_one(settings, asr):
            continue
        if meet.configured(settings) and time.monotonic() >= next_meet:
            try:
                meet.sync_all(settings)
            except Exception:  # the database or Google down: transcription must carry on
                log.exception("Google Meet sync failed; retrying next round")
            next_meet = time.monotonic() + settings.meet_poll_s
        if (server_embed or settings.secret_key) and settings.embed_provider != "none" and time.monotonic() >= next_embed:
            try:
                if embed_one(settings):
                    continue
            except Exception:  # embedding server down or rate-limited: transcription must carry on
                log.exception("embedding for search failed; retrying in %ds", EMBED_RETRY_S)
                next_embed = time.monotonic() + EMBED_RETRY_S
        time.sleep(IDLE_SLEEP_S)


if __name__ == "__main__":
    main()
