"""Inbound connectors: turn a webhook from another system into a call to analyze.

A connector verifies the request and returns an InboundCall with either a transcript or a
recording URL (or a reply to send straight back, for handshakes and events it ignores). Add one by
registering a class under kind "connector"; it is served at POST /v1/orgs/<org>/connectors/<name>/webhook.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import quote

from .registry import register


class Unauthorized(Exception):
    pass


@dataclass(frozen=True)
class InboundCall:
    external_id: str
    transcript: str | None = None
    recording_url: str | None = None
    reply: dict[str, Any] | None = None  # answer the request with this and queue nothing
    source_ref: str | None = None
    delivery_at_ms: int | None = None


@register("connector", "generic")
class GenericWebhook:
    """JSON body {"call_id": "...", "transcript": "..."} or {"call_id": "...", "recording_url": "https://..."},
    signed with header X-Callsight-Signature: sha256=<hex HMAC-SHA256 of the raw body with the shared secret>."""

    name = "generic"

    def __init__(self, *, secret: str, **_: object) -> None:
        self.secret = secret.encode()

    def parse(self, body: bytes, headers: Mapping[str, str]) -> InboundCall:
        expected = "sha256=" + hmac.new(self.secret, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, headers.get("x-callsight-signature", "")):
            raise Unauthorized("bad or missing X-Callsight-Signature")
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise ValueError("body must be JSON") from exc
        if not isinstance(data, dict):
            raise ValueError("body must be a JSON object")
        transcript, url = data.get("transcript"), data.get("recording_url")
        if (transcript is None) == (url is None):
            raise ValueError("send exactly one of transcript or recording_url")
        if not all(isinstance(v, str) for v in (transcript or "", url or "", data.get("call_id", ""))):
            raise ValueError("call_id, transcript and recording_url must be strings")
        return InboundCall(str(data.get("call_id") or "webhook"), transcript, url)


ZOOM_MAX_SKEW_S = 300
# Zoom's own transcript names every speaker, so it beats running speech-to-text on the mixed audio.
_ZOOM_PREFERENCE = ("TRANSCRIPT", "M4A", "MP4")
_ZOOM_EVENTS = ("recording.completed", "recording.transcript_completed")


@register("connector", "zoom")
class ZoomWebhook:
    """Zoom's recording webhooks, verified with the Zoom app's Secret Token: header
    x-zm-signature = "v0=" + HMAC-SHA256(token, "v0:{x-zm-request-timestamp}:{body}").
    Handles Zoom's endpoint URL validation, then queues the meeting's transcript (preferred) or audio.
    Subscribe to one of the two recording events, not both, or each meeting is imported twice."""

    name = "zoom"

    def __init__(self, *, secret: str, now: float | None = None, **_: object) -> None:
        self.secret = secret.encode()
        self.now = now

    def _sign(self, message: bytes) -> str:
        return hmac.new(self.secret, message, hashlib.sha256).hexdigest()

    def parse(self, body: bytes, headers: Mapping[str, str]) -> InboundCall:
        ts = headers.get("x-zm-request-timestamp", "")
        expected = "v0=" + self._sign(b"v0:" + ts.encode() + b":" + body)
        # The validation handshake is checked too: answering unsigned ones would hand out
        # HMACs of attacker-chosen text, which is exactly what a forged signature needs.
        if not hmac.compare_digest(expected, headers.get("x-zm-signature", "")):
            raise Unauthorized("bad or missing x-zm-signature")
        try:
            if not ts.isascii() or not ts.isdecimal() or not (1 <= len(ts) <= 13):
                raise ValueError
            sent_ms = int(ts) * (1 if len(ts) > 11 else 1000)
            sent = sent_ms / 1000  # Zoom documents seconds; accept milliseconds too.
        except ValueError:
            raise Unauthorized("bad x-zm-request-timestamp") from None
        if abs((time.time() if self.now is None else self.now) - sent) > ZOOM_MAX_SKEW_S:
            raise Unauthorized("x-zm-request-timestamp too old; check the server clock")
        try:
            data = json.loads(body)
            event, payload = data["event"], data.get("payload") or {}
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("not a Zoom event") from exc

        if event == "endpoint.url_validation":
            plain = str(payload.get("plainToken", ""))
            return InboundCall("", reply={"plainToken": plain, "encryptedToken": self._sign(plain.encode())})
        if event not in _ZOOM_EVENTS:
            return InboundCall("", reply={"ignored": event})  # 200, so Zoom does not retry

        meeting = payload.get("object") or {}
        files = {f.get("file_type"): f for f in meeting.get("recording_files") or []
                 if isinstance(f, dict) and f.get("status", "completed") == "completed" and f.get("download_url")}
        chosen = next((files[t] for t in _ZOOM_PREFERENCE if t in files), None)
        if chosen is None:
            return InboundCall("", reply={"ignored": "no transcript or audio file in this recording"})
        url = str(chosen["download_url"])
        token = data.get("download_token")
        if token:
            url += ("&" if "?" in url else "?") + "access_token=" + quote(str(token), safe="")
        # Zoom's download links have no file extension; the fragment (never sent to Zoom) tells the worker the type.
        url += "#zoom.vtt" if chosen["file_type"] == "TRANSCRIPT" else f"#zoom.{chosen['file_type'].lower()}"
        name = str(meeting.get("topic") or meeting.get("uuid") or "Zoom meeting")
        occurrence, asset = meeting.get("uuid"), chosen.get("id")
        source_ref = None
        if (isinstance(occurrence, str) and isinstance(asset, str)
                and 0 < len(occurrence) <= 256 and 0 < len(asset) <= 256):
            identity = json.dumps([occurrence, asset], separators=(",", ":")).encode()
            source_ref = "zoom-recording:" + hashlib.sha256(identity).hexdigest()
        return InboundCall(name, recording_url=url, source_ref=source_ref, delivery_at_ms=sent_ms)
