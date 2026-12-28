"""Settings, read from CALLSIGHT_* environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping


GOOGLE_ISSUER = "https://accounts.google.com"
# The diagnostic English model remains available for isolated regression jobs.
# The cutover planner separately permits only the meeting-tested fixed model.
NATIVE_ENGLISH_PROFILES = {"english/en", "multilingual-small/en"}


def native_release_profile(env: Mapping[str, str]) -> str:
    value = env.get("CALLSIGHT_NATIVE_RELEASE_PROFILE", "")
    if value and (value not in NATIVE_ENGLISH_PROFILES
                  or env.get("CALLSIGHT_ASR_PROVIDER", "") != "native_ct2_full"
                  or env.get("CALLSIGHT_DIARIZATION", "")):
        raise ValueError("Unsupported native release profile; fixed English transcription only")
    return value



def _csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(part.strip() for part in value.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "none"  # "none" = rule-based only; "ollama" = local LLM; "gemini" = Gemini API
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3-flash-preview"
    competitors: tuple[str, ...] = ()
    rep_names: tuple[str, ...] = ()
    database_url: str = ""
    s3_endpoint: str = ""  # host:port of MinIO / S3; empty = audio upload disabled
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "recordings"
    s3_secure: bool = False  # True for https endpoints
    secret_key: str = ""  # signs short-lived recording links; set it when running more than one API process
    oidc_issuer: str = ""  # single sign-on via any OpenID Connect provider; empty = disabled
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    public_url: str = "http://localhost:8000"  # where users reach callsight; the OIDC redirect URI is built from it
    super_admin_emails: tuple[str, ...] = ()  # platform administrators allowed to use Google sign-in
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    resend_api_key: str = ""
    diarization: str = ""  # "pyannote" separates speakers in mono recordings (needs the diarize extra + HF_TOKEN)
    diarization_model: str = "pyannote/speaker-diarization-community-1"
    hf_token: str = ""
    retention_days: int = 0  # delete calls (and recordings) older than this; 0 = keep forever
    analyzers: tuple[str, ...] = ()  # empty = pipeline.DEFAULT_ANALYZERS (or DEFAULT_LLM_ANALYZERS with an LLM)
    asr_provider: str = "whisper"  # isolated direct_ct2/native_ct2_long require explicit opt-in
    native_release_profile: str = ""  # explicit, fixed English, production overlay only
    direct_ct2_socket: str = ""
    whisper_model: str = "small"  # faster-whisper size: tiny, base, small, medium, large-v3
    embed_model: str = ""  # Ollama embedding model for semantic search, e.g. mxbai-embed-large; empty = off
    embed_provider: str = ""  # "", "ollama", "gemini", or "none"
    gemini_embed_model: str = "gemini-embedding-001"
    google_client_id: str = ""  # OAuth client for the Google Meet connector; empty = off (see meet.py)
    google_client_secret: str = ""
    meet_poll_s: int = 300  # how often the worker looks for new Meet transcripts
    cors_origins: tuple[str, ...] = ()  # explicit allowed origins when frontend runs on a separate host/port
    static_dir: str = ""  # override path to built frontend assets (defaults to package static/)
    scorecard_weights: Mapping[str, int] | None = None  # loaded from the workspace
    scorecard_playbook: Mapping[str, object] | None = None  # versioned workspace playbook

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        google_id = env.get("CALLSIGHT_GOOGLE_CLIENT_ID", "").strip()
        google_secret = env.get("CALLSIGHT_GOOGLE_CLIENT_SECRET", "").strip()
        # Sign-in uses the Meet connector's Google client unless another OIDC provider is set.
        use_google = not env.get("CALLSIGHT_OIDC_ISSUER") and bool(google_id)
        return cls(
            llm_provider=env.get("CALLSIGHT_LLM_PROVIDER", "none").strip().lower() or "none",
            ollama_url=env.get("CALLSIGHT_OLLAMA_URL", cls.ollama_url),
            ollama_model=env.get("CALLSIGHT_OLLAMA_MODEL", cls.ollama_model),
            gemini_api_key=(env.get("CALLSIGHT_GEMINI_API_KEY") or env.get("GEMINI_API_KEY") or "").strip(),
            gemini_model=env.get("CALLSIGHT_GEMINI_MODEL", cls.gemini_model).strip() or cls.gemini_model,
            competitors=_csv(env.get("CALLSIGHT_COMPETITORS")),
            rep_names=_csv(env.get("CALLSIGHT_REP_NAMES")),
            database_url=env.get("CALLSIGHT_DATABASE_URL", ""),
            s3_endpoint=env.get("CALLSIGHT_S3_ENDPOINT", ""),
            s3_access_key=env.get("CALLSIGHT_S3_ACCESS_KEY", ""),
            s3_secret_key=env.get("CALLSIGHT_S3_SECRET_KEY", ""),
            s3_bucket=env.get("CALLSIGHT_S3_BUCKET", cls.s3_bucket),
            s3_secure=env.get("CALLSIGHT_S3_SECURE", "").strip().lower() in ("1", "true", "yes"),
            secret_key=env.get("CALLSIGHT_SECRET_KEY", ""),
            oidc_issuer=GOOGLE_ISSUER if use_google else env.get("CALLSIGHT_OIDC_ISSUER", "").rstrip("/"),
            oidc_client_id=google_id if use_google else env.get("CALLSIGHT_OIDC_CLIENT_ID", ""),
            oidc_client_secret=google_secret if use_google else env.get("CALLSIGHT_OIDC_CLIENT_SECRET", ""),
            public_url=env.get("CALLSIGHT_PUBLIC_URL", cls.public_url).rstrip("/"),
            super_admin_emails=tuple(email.lower() for email in _csv(env.get("CALLSIGHT_SUPER_ADMIN_EMAILS"))),
            smtp_host=env.get("CALLSIGHT_SMTP_HOST", "").strip(),
            smtp_port=int(env.get("CALLSIGHT_SMTP_PORT") or 587),
            smtp_username=env.get("CALLSIGHT_SMTP_USERNAME", "").strip(),
            smtp_password=env.get("CALLSIGHT_SMTP_PASSWORD", ""),
            smtp_from=env.get("CALLSIGHT_SMTP_FROM", "").strip(),
            smtp_starttls=env.get("CALLSIGHT_SMTP_STARTTLS", "true").strip().lower() not in ("0", "false", "no"),
            resend_api_key=env.get("CALLSIGHT_RESEND_API_KEY", "").strip() or env.get("RESEND_API_KEY", "").strip(),
            diarization=env.get("CALLSIGHT_DIARIZATION", "").strip().lower(),
            diarization_model=env.get("CALLSIGHT_DIARIZATION_MODEL", cls.diarization_model),
            hf_token=env.get("HF_TOKEN", ""),
            retention_days=int(env.get("CALLSIGHT_RETENTION_DAYS") or 0),
            analyzers=_csv(env.get("CALLSIGHT_ANALYZERS")),
            asr_provider=env.get("CALLSIGHT_ASR_PROVIDER", "whisper").strip().lower() or "whisper",
            native_release_profile=native_release_profile(env),
            direct_ct2_socket=env.get("CALLSIGHT_DIRECT_CT2_SOCKET", "").strip(),
            whisper_model=env.get("CALLSIGHT_WHISPER_MODEL", cls.whisper_model),
            embed_model=env.get("CALLSIGHT_EMBED_MODEL", "").strip(),
            embed_provider=env.get("CALLSIGHT_EMBED_PROVIDER", "").strip().lower(),
            gemini_embed_model=env.get("CALLSIGHT_GEMINI_EMBED_MODEL", cls.gemini_embed_model).strip()
            or cls.gemini_embed_model,
            google_client_id=google_id,
            google_client_secret=google_secret,
            meet_poll_s=int(env.get("CALLSIGHT_MEET_POLL_S") or 300),
            cors_origins=_csv(env.get("CALLSIGHT_CORS_ORIGINS")),
            static_dir=env.get("CALLSIGHT_STATIC_DIR", "").strip(),
        )
