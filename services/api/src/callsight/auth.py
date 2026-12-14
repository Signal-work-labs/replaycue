"""API keys, organizations and signed recording links."""

from __future__ import annotations

import base64
import hashlib
import re
import hmac
import logging
import secrets
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal
from typing import TYPE_CHECKING
from urllib.parse import urlencode
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

if TYPE_CHECKING:
    from cryptography.fernet import Fernet

    from .config import Settings

log = logging.getLogger(__name__)
KEY_PREFIX = "cs_"
RECORDING_LINK_TTL_S = 15 * 60
KeyPurpose = Literal["workspace", "import", "read", "export"]


@dataclass(frozen=True)
class Principal:
    org_id: UUID
    actor: str  # for the audit log, e.g. "key:laptop"
    admin: bool = False
    key_id: UUID | None = None
    purpose: KeyPurpose = "workspace"
    session_id: UUID | None = None

    @property
    def subject(self) -> str:
        return f"api-key:{self.key_id}" if self.key_id else self.actor


def hash_key(key: str) -> str:
    # Keys are 256-bit random tokens, so a fast hash is enough (no password-style stretching needed).
    return hashlib.sha256(key.encode()).hexdigest()


def _org_id(conn: psycopg.Connection, org_name: str) -> UUID:
    conn.execute("INSERT INTO orgs (name) VALUES (%s) ON CONFLICT (name) DO NOTHING", (org_name,))
    return conn.execute("SELECT id FROM orgs WHERE name = %s", (org_name,)).fetchone()["id"]


def add_key(
    conn: psycopg.Connection, org_id: UUID, key_name: str, admin: bool, actor: str, *,
    purpose: KeyPurpose = "workspace", expires_at: datetime | None = None,
) -> tuple[str, UUID]:
    """Create an API key in an org. Returns (key, id); only the key's hash is stored."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    with conn.transaction():
        key_id = conn.execute(
            "INSERT INTO api_keys (org_id, name, key_hash, admin, purpose, expires_at)"
            " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (org_id, key_name, hash_key(key), admin, purpose, expires_at),
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO audit_log (org_id, actor, action, target, details) VALUES (%s, %s, 'key.create', %s, %s)",
            (org_id, actor, key_name, Jsonb({
                "admin": admin, "key_id": str(key_id), "purpose": purpose,
                "expires_at": expires_at.isoformat() if expires_at else None,
            })),
        )
    return key, key_id


def create_key(
    conn: psycopg.Connection, org_name: str, key_name: str, admin: bool = False, *,
    purpose: KeyPurpose = "workspace", expires_at: datetime | None = None,
) -> str:
    """Create an API key for an org (creating the org if needed). Returns the key; only its hash is stored."""
    with conn.transaction():
        return add_key(
            conn, _org_id(conn, org_name), key_name, admin, "admin-cli",
            purpose=purpose, expires_at=expires_at,
        )[0]


def revoke_key_id(conn: psycopg.Connection, org_id: UUID, key_id: UUID, actor: str) -> str | None:
    """Revoke one active key in this org. Returns its name, or None if there is no such active key."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE api_keys SET revoked_at = now() WHERE id = %s AND org_id = %s AND revoked_at IS NULL RETURNING name",
            (key_id, org_id),
        ).fetchone()
        if row:
            conn.execute(
                "INSERT INTO audit_log (org_id, actor, action, target) VALUES (%s, %s, 'key.revoke', %s)",
                (org_id, actor, row["name"]),
            )
    return row["name"] if row else None


def revoke_key(conn: psycopg.Connection, org_name: str, key_name: str) -> int:
    with conn.transaction():
        return conn.execute(
            "UPDATE api_keys SET revoked_at = now() FROM orgs"
            " WHERE api_keys.org_id = orgs.id AND orgs.name = %s AND api_keys.name = %s AND revoked_at IS NULL",
            (org_name, key_name),
        ).rowcount


def principal_for_key(conn: psycopg.Connection, key: str) -> Principal | None:
    row = conn.execute(
        "SELECT id, org_id, name, admin, purpose FROM api_keys WHERE key_hash = %s AND revoked_at IS NULL"
        " AND (expires_at IS NULL OR expires_at > now())", (hash_key(key),)
    ).fetchone()
    return Principal(row["org_id"], f"key:{row['name']}", row["admin"], row["id"], row["purpose"]) if row else None


def principal_for_key_id(conn: psycopg.Connection, org_id: UUID, key_id: UUID) -> Principal | None:
    row = conn.execute(
        "SELECT name, admin, purpose FROM api_keys WHERE id = %s AND org_id = %s AND revoked_at IS NULL"
        " AND (expires_at IS NULL OR expires_at > now())", (key_id, org_id),
    ).fetchone()
    return Principal(org_id, f"key:{row['name']}", row["admin"], key_id, row["purpose"]) if row else None


def start_browser_session(
    conn: psycopg.Connection, org_id: UUID, hours: int, *, email: str | None = None, key_id: UUID | None = None,
) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM browser_sessions WHERE expires_at <= now()")
    conn.execute(
        "INSERT INTO browser_sessions (org_id, token_hash, email, api_key_id, expires_at)"
        " VALUES (%s, %s, %s, %s, now() + make_interval(hours => %s))",
        (org_id, hash_key(token), email, key_id, hours),
    )
    return token


def end_browser_session(conn: psycopg.Connection, token: str) -> None:
    conn.execute("DELETE FROM browser_sessions WHERE token_hash = %s", (hash_key(token),))


def browser_principal(conn: psycopg.Connection, *, token: str) -> Principal | None:
    row = conn.execute(
        "SELECT id, org_id, email, api_key_id FROM browser_sessions"
        " WHERE expires_at > now() AND token_hash = %s",
        (hash_key(token),),
    ).fetchone()
    if not row:
        return None
    org_id = row["org_id"]
    if row["api_key_id"]:
        return None
    email = row["email"]
    member = conn.execute(
        "SELECT role FROM workspace_members WHERE org_id = %s AND email = %s AND revoked_at IS NULL",
        (org_id, email),
    ).fetchone()
    if member:
        return Principal(
            org_id, f"user:{email}", member["role"] == "admin" or is_email_admin(conn, org_id, email),
            session_id=row["id"],
        )
    return None


def start_platform_session(conn: psycopg.Connection, email: str, hours: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM platform_sessions WHERE expires_at <= now()")
    conn.execute(
        "INSERT INTO platform_sessions (token_hash, email, expires_at)"
        " VALUES (%s, %s, now() + make_interval(hours => %s))",
        (hash_key(token), email.lower(), hours),
    )
    return token


def platform_session_email(conn: psycopg.Connection, token: str) -> str | None:
    row = conn.execute(
        "SELECT email FROM platform_sessions WHERE token_hash = %s AND expires_at > now()",
        (hash_key(token),),
    ).fetchone()
    return row["email"] if row else None


def end_platform_session(conn: psycopg.Connection, token: str) -> None:
    conn.execute("DELETE FROM platform_sessions WHERE token_hash = %s", (hash_key(token),))


def key_expiry(days: int) -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=days)


# --- single sign-on: email domain -> organization -----------------------------------------

_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_EMAIL_LOCAL = re.compile(r"^[a-z0-9!#$%&'*+/=?^_`{|}~.-]+$")


def normalize_domain(domain: str) -> str:
    domain = domain.strip().lower().lstrip("@")
    if not _DOMAIN.match(domain):
        raise ValueError(f"not a valid domain: {domain!r}")
    return domain


def allow_domain(conn: psycopg.Connection, org_name: str, domain: str) -> None:
    """People who sign in with a verified email at `domain` join `org_name` (created if needed)."""
    domain = normalize_domain(domain)
    with conn.transaction():
        conn.execute("INSERT INTO orgs (name) VALUES (%s) ON CONFLICT (name) DO NOTHING", (org_name,))
        org_id = conn.execute("SELECT id FROM orgs WHERE name = %s", (org_name,)).fetchone()["id"]
        conn.execute(
            "INSERT INTO org_domains (domain, org_id) VALUES (%s, %s)"
            " ON CONFLICT (domain) DO UPDATE SET org_id = EXCLUDED.org_id",
            (domain, org_id),
        )
        conn.execute(
            "INSERT INTO audit_log (org_id, actor, action, target) VALUES (%s, 'admin-cli', 'domain.allow', %s)",
            (org_id, domain),
        )


def disallow_domain(conn: psycopg.Connection, domain: str) -> int:
    with conn.transaction():
        return conn.execute("DELETE FROM org_domains WHERE domain = %s", (normalize_domain(domain),)).rowcount


def remove_org_domain(conn: psycopg.Connection, org_id: UUID, domain: str, actor: str) -> bool:
    """Stop sign-in for one of this org's domains (its sessions end at once). False if it isn't this org's."""
    try:
        domain = normalize_domain(domain)
    except ValueError:
        return False
    with conn.transaction():
        removed = conn.execute("DELETE FROM org_domains WHERE domain = %s AND org_id = %s", (domain, org_id)).rowcount
        if removed:
            conn.execute(
                "INSERT INTO audit_log (org_id, actor, action, target) VALUES (%s, %s, 'domain.disallow', %s)",
                (org_id, actor, domain),
            )
    return bool(removed)


# --- admins who sign in with SSO ------------------------------------------------------------

def normalize_email(email: str) -> str:
    local, at, domain = email.strip().lower().rpartition("@")
    if (not at or not local or len(email) > 254 or len(local) > 64 or not _EMAIL_LOCAL.fullmatch(local)
            or local.startswith(".") or local.endswith(".") or ".." in local):
        raise ValueError(f"not a valid email: {email!r}")
    return f"{local}@{normalize_domain(domain)}"


def set_email_admin(conn: psycopg.Connection, org_id: UUID, email: str, admin: bool, actor: str) -> bool:
    """Grant or remove admin for a signed-in email. Returns whether anything changed."""
    email = normalize_email(email)
    with conn.transaction():
        if admin:
            changed = conn.execute(
                "INSERT INTO org_admins (org_id, email) VALUES (%s, %s) ON CONFLICT DO NOTHING", (org_id, email)
            ).rowcount
        else:
            removed_email_role = conn.execute(
                "DELETE FROM org_admins WHERE org_id = %s AND email = %s", (org_id, email)
            ).rowcount
            demoted_member = conn.execute(
                "UPDATE workspace_members SET role = 'member' WHERE org_id = %s AND email = %s"
                " AND role = 'admin' AND revoked_at IS NULL", (org_id, email)
            ).rowcount
            changed = removed_email_role or demoted_member
        if changed:
            conn.execute(
                "INSERT INTO audit_log (org_id, actor, action, target) VALUES (%s, %s, %s, %s)",
                (org_id, actor, "admin.grant" if admin else "admin.revoke", email),
            )
    return bool(changed)


def is_email_admin(conn: psycopg.Connection, org_id: UUID, email: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM org_admins WHERE org_id = %s AND email = %s", (org_id, email.strip().lower())
    ).fetchone() is not None


def org_for_email(conn: psycopg.Connection, email: str) -> UUID | None:
    """The organization a verified email belongs to, by its domain; None if the domain is not allowed."""
    _, _, domain = email.strip().lower().rpartition("@")
    if not domain:
        return None
    row = conn.execute("SELECT org_id FROM org_domains WHERE domain = %s", (domain,)).fetchone()
    return row["org_id"] if row else None


# --- signed recording links: an <audio> element cannot send an Authorization header ----------

_FALLBACK_SECRET = secrets.token_hex(32)


def _link_secret(configured: str) -> bytes:
    if not configured:
        # shortcut: per-process secret, so links break on restart and across API replicas;
        # set CALLSIGHT_SECRET_KEY in any real deployment.
        return _FALLBACK_SECRET.encode()
    return configured.encode()


def _link_sig(call_id: UUID, org_id: UUID, actor: str, expires: int, secret: str) -> str:
    message = f"{call_id}\n{org_id}\n{actor}\n{expires}".encode()
    return hmac.new(_link_secret(secret), message, hashlib.sha256).hexdigest()


def sign_recording(call_id: UUID, org_id: UUID, actor: str, secret: str, now: float | None = None) -> str:
    """A link that plays one call's recording for a few hours. The actor is signed in, so the
    audit log still records who listened."""
    expires = int((time.time() if now is None else now) + RECORDING_LINK_TTL_S)
    query = urlencode({"org": org_id, "by": actor, "expires": expires,
                       "sig": _link_sig(call_id, org_id, actor, expires, secret)})
    return f"/v1/calls/{call_id}/recording?{query}"


def verify_recording(call_id: UUID, org_id: UUID, actor: str, expires: int, sig: str, secret: str) -> bool:
    if expires < time.time() or not re.fullmatch(r"[a-f0-9]{64}", sig):
        return False
    return hmac.compare_digest(_link_sig(call_id, org_id, actor, expires, secret), sig)


def cipher(settings: Settings) -> Fernet:
    """Encrypts tokens Callsight keeps for other services (Google, HubSpot), keyed by CALLSIGHT_SECRET_KEY."""
    from cryptography.fernet import Fernet

    key = hashlib.sha256(b"callsight-stored-tokens\n" + settings.secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def decrypt_org_gemini_key(conn: psycopg.Connection, settings: Settings, org_id: UUID) -> str | None:
    """Decrypt the org's stored Gemini API key, returning None if unset or un-decryptable."""
    if conn is None:
        return None
    from cryptography.fernet import InvalidToken

    from . import store

    cfg = store.org_gemini_config(conn, org_id)
    enc = cfg.get("api_key_enc")
    if not enc:
        return None
    try:
        return cipher(settings).decrypt(enc.encode()).decode()
    except InvalidToken:
        return None


def settings_for_org(
    conn: psycopg.Connection, org_id: UUID, settings: Settings, deal_stage: str | None = None,
) -> Settings:
    """Apply the workspace scorecard and Gemini overrides on top of server settings."""
    if conn is None:
        return settings
    from dataclasses import replace

    from . import store

    settings = replace(settings, scorecard_weights=store.org_scorecard_weights(conn, org_id))
    playbook = store.org_stage_playbook(conn, org_id, deal_stage) or store.org_scorecard_playbook(conn, org_id)
    settings = replace(settings, scorecard_playbook=playbook)
    cfg = store.org_gemini_config(conn, org_id)
    key = decrypt_org_gemini_key(conn, settings, org_id)
    model = cfg.get("model") or settings.gemini_model
    if key:
        return replace(settings, llm_provider="gemini", gemini_api_key=key, gemini_model=model)
    if settings.llm_provider == "gemini" and cfg.get("model"):
        return replace(settings, gemini_model=model)
    return settings


@dataclass(frozen=True)
class EmbeddingConfig:
    provider: str  # "ollama" or "gemini"
    model: str
    api_key: str = ""


def embedding_for_org(settings: Settings, org_gemini_key: str | None = None) -> EmbeddingConfig | None:
    """Resolve whether semantic search is active for an org and which provider/model to use."""
    if settings.embed_provider == "none":
        return None
    if settings.embed_model:
        provider = settings.embed_provider or ("gemini" if settings.embed_model.startswith("gemini-") else "ollama")
        if provider == "gemini":
            key = org_gemini_key or settings.gemini_api_key
            return EmbeddingConfig("gemini", settings.embed_model, key) if key else None
        return EmbeddingConfig("ollama", settings.embed_model)
    if org_gemini_key:
        return EmbeddingConfig("gemini", settings.gemini_embed_model, org_gemini_key)
    if settings.llm_provider == "gemini" and settings.gemini_api_key:
        return EmbeddingConfig("gemini", settings.gemini_embed_model, settings.gemini_api_key)
    return None
