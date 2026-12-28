"""Postgres persistence for analyzed calls (schema: callsight/migrations). Requires psycopg."""

from __future__ import annotations

import atexit
import threading
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from . import trackers
from .models import AudioGap, CallReport, Segment, Transcript, UNVERIFIED_SPEAKER

POOL_MAX_SIZE = 10  # per process; FastAPI's threadpool waits for a free connection beyond this
_pools: dict[str, ConnectionPool] = {}
_pools_lock = threading.Lock()


@atexit.register
def _close_pools() -> None:
    for pool in _pools.values():
        pool.close(timeout=2)


def connect(database_url: str) -> AbstractContextManager[psycopg.Connection]:
    """A pooled connection: `with connect(url) as conn:` commits on success, rolls back on error,
    and returns the connection to the pool."""
    pool = _pools.get(database_url)
    if pool is None:
        with _pools_lock:
            pool = _pools.get(database_url)
            if pool is None:
                pool = ConnectionPool(
                    database_url, kwargs={"row_factory": dict_row}, min_size=1, max_size=POOL_MAX_SIZE,
                    check=ConnectionPool.check_connection,  # survives a database restart
                    open=True, name="callsight",
                )
                _pools[database_url] = pool
    return pool.connection()


# The immutable claim timestamp fences attempts. Renewal updates a separate
# column so an active multi-hour job is not reclaimed or counted as another import.
STALE_CLAIM = "2 hours"
FRESH_CLAIM = f"COALESCE(claim_heartbeat_at, claimed_at) >= clock_timestamp() - interval '{STALE_CLAIM}'"


def _insert_results(conn: psycopg.Connection, call_id: UUID, transcript: Transcript, report: CallReport) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO segments (call_id, idx, start_s, speaker, text) VALUES (%s, %s, %s, %s, %s)",
            [(call_id, s.id, s.start_s, s.speaker, s.text) for s in transcript.segments],
        )
        cur.executemany(
            "INSERT INTO insights (call_id, idx, kind, severity, title, detail, evidence)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (call_id, i, ins.kind, ins.severity, ins.title, ins.detail,
                 Jsonb([asdict(e) for e in ins.evidence]))
                for i, ins in enumerate(report.insights)
            ],
        )


def save_call(
    conn: psycopg.Connection, org_id: UUID, transcript: Transcript, report: CallReport, source: str = "text",
    source_ref: str | None = None,
) -> UUID:
    """Insert the call, its segments and insights in one transaction; returns the new call id."""
    with conn.transaction():
        call_id = conn.execute(
            "INSERT INTO calls (org_id, external_id, source, duration_s, summary, talk_share, stats, source_ref)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (org_id, report.call_id, source, report.duration_s, report.summary, Jsonb(report.talk_share),
             Jsonb(report.stats), source_ref),
        ).fetchone()["id"]
        _insert_results(conn, call_id, transcript, report)
    return call_id


def create_queued_call(
    conn: psycopg.Connection, org_id: UUID, call_id: UUID, external_id: str, recording_key: str | None = None,
    recording_url: str | None = None, source: str = "audio",
    speaker_names: dict[str, str] | None = None, rep_speaker: str | None = None,
    source_ref: str | None = None, zoom_delivery_at_ms: int | None = None,
) -> None:
    """Register a recording for the worker: already in storage (key) or to be fetched (url).
    `speaker_names` maps stereo channel labels to people; the worker applies it to stereo recordings."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO calls (id, org_id, external_id, source, status, recording_key, recording_url,"
            " speaker_names, rep_speaker, source_ref, zoom_delivery_at_ms) VALUES (%s, %s, %s, %s, 'queued', %s, %s, %s, %s, %s, %s)",
            (call_id, org_id, external_id, source, recording_key, recording_url,
             Jsonb(speaker_names) if speaker_names else None, rep_speaker, source_ref, zoom_delivery_at_ms),
        )


def has_declared_native_profile(conn: psycopg.Connection, org_id: UUID, call_id: UUID, profile: str) -> bool:
    """The authenticated upload and its declaration are committed together.
    Old jobs and raw connector recordings never acquire a declaration implicitly.
    """
    return bool(conn.execute(
        "SELECT 1 FROM audit_log WHERE org_id = %s AND target = %s AND action = 'call.create'"
        " AND details->>'source' = 'audio' AND details->>'native_release_profile' = %s LIMIT 1",
        (org_id, str(call_id), profile),
    ).fetchone())


def set_recording_key(conn: psycopg.Connection, call_id: UUID, claimed_at: datetime, key: str) -> bool:
    with conn.transaction():
        return bool(conn.execute(
            "UPDATE calls SET recording_key = %s, recording_url = CASE WHEN source = 'zoom' THEN NULL ELSE recording_url END"
            f" WHERE id = %s AND status = 'processing' AND claimed_at = %s AND {FRESH_CLAIM}",
            (key, call_id, claimed_at),
        ).rowcount)


def recording_key(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> str | None:
    row = conn.execute(
        "SELECT recording_key FROM calls WHERE id = %s AND org_id = %s", (call_id, org_id)
    ).fetchone()
    return row["recording_key"] if row else None


def audit(
    conn: psycopg.Connection, org_id: UUID, actor: str, action: str, target: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    with conn.transaction():
        conn.execute(
            "INSERT INTO audit_log (org_id, actor, action, target, details) VALUES (%s, %s, %s, %s, %s)",
            (org_id, actor, action, target, Jsonb(details or {})),
        )


def list_workspace_saved_views(conn: psycopg.Connection, org_id: UUID) -> list[dict[str, Any]]:
    """List call views shared with one workspace."""
    return conn.execute(
        "SELECT id, name, filters, created_by, created_at FROM workspace_saved_views"
        " WHERE org_id = %s ORDER BY lower(name), id",
        (org_id,),
    ).fetchall()


def create_workspace_saved_view(
    conn: psycopg.Connection, org_id: UUID, name: str, filters: dict[str, Any], actor: str,
) -> dict[str, Any] | None:
    """Create an org-scoped saved view; return None when its name is already in use."""
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO workspace_saved_views (org_id, name, filters, created_by)"
            " VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING"
            " RETURNING id, name, filters, created_by, created_at",
            (org_id, name, Jsonb(filters), actor),
        ).fetchone()
        if row:
            audit(conn, org_id, actor, "saved_view.create", str(row["id"]), {"name": name})
    return row


def delete_workspace_saved_view(conn: psycopg.Connection, org_id: UUID, view_id: UUID, actor: str) -> str | None:
    """Delete one view from this workspace and record the action."""
    with conn.transaction():
        row = conn.execute(
            "DELETE FROM workspace_saved_views WHERE id = %s AND org_id = %s RETURNING name",
            (view_id, org_id),
        ).fetchone()
        if row:
            audit(conn, org_id, actor, "saved_view.delete", str(view_id), {"name": row["name"]})
    return row["name"] if row else None


def record_connector_import_rejection(
    conn: psycopg.Connection, org_id: UUID, source: str, failure_code: str,
) -> None:
    """Record only safe metadata for an authenticated connector delivery rejected before import."""
    with conn.transaction():
        conn.execute(
            "INSERT INTO connector_import_rejections (org_id, source, failure_code) VALUES (%s, %s, %s)",
            (org_id, source, failure_code),
        )
        conn.execute(
            "DELETE FROM connector_import_rejections WHERE org_id = %s AND occurred_at < now() - interval '30 days'",
            (org_id,),
        )
        conn.execute(
            "DELETE FROM connector_import_rejections WHERE org_id = %s AND id NOT IN ("
            " SELECT id FROM connector_import_rejections WHERE org_id = %s"
            " ORDER BY occurred_at DESC, id DESC LIMIT 500)",
            (org_id, org_id),
        )


def list_connector_import_rejections(
    conn: psycopg.Connection, org_id: UUID, limit: int,
) -> list[dict[str, Any]]:
    """Return recent rejected deliveries for the current workspace, newest first."""
    return conn.execute(
        "SELECT id, source, failure_code, occurred_at FROM connector_import_rejections"
        " WHERE org_id = %s ORDER BY occurred_at DESC, id DESC LIMIT %s",
        (org_id, limit),
    ).fetchall()


def trends(conn: psycopg.Connection, org_id: UUID, days: int) -> dict[str, Any]:
    """Aggregates over finished calls created in the last `days` days, for the Trends page."""
    window = ("c.org_id = %s AND c.status = 'done' AND c.created_at >= now() - make_interval(days => %s)", (org_id, days))
    totals = conn.execute(
        "SELECT count(*) AS calls,"
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM insights i WHERE i.call_id = c.id AND i.kind = 'no_next_step'))"
        "   AS calls_without_next_step,"
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM insights i WHERE i.call_id = c.id AND i.severity = 'high'))"
        "   AS calls_with_high"
        f" FROM calls c WHERE {window[0]}", window[1],
    ).fetchone()
    # Each kind counted once per call: "how many calls raised a pricing objection", not how many lines.
    kinds = conn.execute(
        "SELECT i.kind, count(DISTINCT c.id) AS calls FROM calls c JOIN insights i ON i.call_id = c.id"
        f" WHERE {window[0]} AND i.kind NOT IN ('next_step', 'action_item')"
        " GROUP BY i.kind ORDER BY calls DESC, i.kind", window[1],
    ).fetchall()
    competitors = conn.execute(
        "SELECT substring(i.title FROM 'Competitor mentioned: (.*)') AS name, count(DISTINCT c.id) AS calls"
        " FROM calls c JOIN insights i ON i.call_id = c.id"
        f" WHERE {window[0]} AND i.kind = 'competitor_mention'"
        " GROUP BY name ORDER BY calls DESC, name", window[1],
    ).fetchall()
    weekly = conn.execute(
        "SELECT date_trunc('week', c.created_at)::date AS week, count(*) AS calls,"
        " count(*) FILTER (WHERE EXISTS (SELECT 1 FROM insights i WHERE i.call_id = c.id AND i.severity = 'high'))"
        "   AS calls_with_high"
        f" FROM calls c WHERE {window[0]} GROUP BY week ORDER BY week", window[1],
    ).fetchall()
    attention = conn.execute(
        "SELECT c.id, c.external_id, c.created_at,"
        " count(*) FILTER (WHERE i.severity = 'high') AS high_count,"
        " count(*) FILTER (WHERE i.severity = 'medium') AS medium_count"
        f" FROM calls c JOIN insights i ON i.call_id = c.id WHERE {window[0]}"
        " GROUP BY c.id HAVING count(*) FILTER (WHERE i.severity IN ('high', 'medium')) > 0"
        " ORDER BY high_count DESC, medium_count DESC, c.created_at DESC LIMIT 10", window[1],
    ).fetchall()
    # Calls analyzed before scoring existed have no stats until re-analyzed; they are left out here.
    reps = conn.execute(
        "SELECT c.stats->>'rep' AS rep, count(*) AS calls, round(avg((c.stats->>'score')::int))::int AS score,"
        " round(avg((c.stats->>'talk_share')::float)::numeric, 3)::float AS talk_share,"
        " round(avg((c.stats->>'longest_monologue_s')::float))::int AS longest_monologue_s,"
        " round(avg((c.stats->>'questions')::float)::numeric, 1)::float AS questions"
        f" FROM calls c WHERE {window[0]} AND c.stats ? 'score'"
        " GROUP BY rep ORDER BY score DESC, rep", window[1],
    ).fetchall()
    # shortcut: one regex scan of the window's segments per tracker; add a stored index past ~100k lines.
    tracked = [
        {"name": t["name"], **conn.execute(
            "SELECT count(DISTINCT c.id) AS calls, count(*) AS mentions FROM calls c JOIN segments s ON s.call_id = c.id"
            f" WHERE {window[0]} AND s.text ~* %s", (*window[1], trackers.sql_pattern(t["phrases"]))).fetchone()}
        for t in org_trackers(conn, org_id)
    ]
    totals["avg_score"] = (
        round(sum(r["score"] * r["calls"] for r in reps) / sum(r["calls"] for r in reps)) if reps else None
    )
    return {"days": days, "totals": totals, "kinds": kinds, "competitors": competitors,
            "weekly": weekly, "needs_attention": attention, "reps": reps,
            "trackers": tracked}


def access_overview(conn: psycopg.Connection, org_id: UUID) -> dict[str, Any]:
    """Who can get in: API keys (never their hashes), allowed sign-in domains, admins, recent sign-ins."""
    return {
        "keys": conn.execute(
            "SELECT id, name, admin, purpose, created_at, revoked_at, expires_at,"
            " (expires_at IS NOT NULL AND expires_at <= now()) AS expired FROM api_keys WHERE org_id = %s"
            " ORDER BY revoked_at NULLS FIRST, created_at DESC",
            (org_id,),
        ).fetchall(),
        "domains": conn.execute(
            "SELECT domain, created_at FROM org_domains WHERE org_id = %s ORDER BY domain", (org_id,)
        ).fetchall(),
        "admins": conn.execute(
            "SELECT email, min(created_at) AS created_at FROM ("
            " SELECT email, created_at FROM org_admins WHERE org_id = %s"
            " UNION ALL"
            " SELECT email, created_at FROM workspace_members WHERE org_id = %s AND role = 'admin' AND revoked_at IS NULL"
            ") AS workspace_admins GROUP BY email ORDER BY email", (org_id, org_id)
        ).fetchall(),
        "sign_ins": conn.execute(
            "SELECT target AS email, max(at) AS last_sign_in, count(*) AS sign_ins FROM audit_log"
            " WHERE org_id = %s AND action = 'user.sign_in' GROUP BY target ORDER BY last_sign_in DESC LIMIT 50",
            (org_id,),
        ).fetchall(),
    }


def workspace_member_role(conn: psycopg.Connection, org_id: UUID, email: str) -> str | None:
    row = conn.execute(
        "SELECT role FROM workspace_members WHERE org_id = %s AND email = %s AND revoked_at IS NULL",
        (org_id, email.lower()),
    ).fetchone()
    return row["role"] if row else None


def workspace_memberships(conn: psycopg.Connection, email: str) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT m.org_id, o.name, m.role FROM workspace_members m JOIN orgs o ON o.id = m.org_id"
        " WHERE m.email = %s AND m.revoked_at IS NULL ORDER BY o.name",
        (email.lower(),),
    ).fetchall()


def can_send_email_login(conn: psycopg.Connection, email: str) -> bool:
    # Serialize requests for one address so simultaneous requests cannot bypass the limit.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"email-login:{email.lower()}",))
    conn.execute("DELETE FROM email_login_tokens WHERE expires_at < now() - interval '1 day'")
    row = conn.execute(
        "SELECT count(*) AS n FROM email_login_tokens WHERE email = %s"
        " AND created_at > now() - interval '1 hour'",
        (email.lower(),),
    ).fetchone()
    return row["n"] < 5


def create_email_login_token(
    conn: psycopg.Connection, email: str, org_id: UUID | None, platform_admin: bool, token_hash: str,
) -> None:
    conn.execute(
        "INSERT INTO email_login_tokens (token_hash, email, org_id, platform_admin, expires_at)"
        " VALUES (%s, %s, %s, %s, now() + interval '15 minutes')",
        (token_hash, email.lower(), org_id, platform_admin),
    )


def consume_email_login_token(conn: psycopg.Connection, token_hash: str) -> dict[str, Any] | None:
    return conn.execute(
        "UPDATE email_login_tokens SET used_at = now() WHERE token_hash = %s AND used_at IS NULL"
        " AND expires_at > now() RETURNING email, org_id, platform_admin",
        (token_hash,),
    ).fetchone()


def revoke_email_login_token(conn: psycopg.Connection, token_hash: str) -> None:
    conn.execute("DELETE FROM email_login_tokens WHERE token_hash = %s AND used_at IS NULL", (token_hash,))


def platform_orgs(conn: psycopg.Connection) -> list[dict[str, Any]]:
    return conn.execute("SELECT id, name, created_at FROM orgs ORDER BY name").fetchall()


def platform_audit(conn: psycopg.Connection, actor_email: str, action: str, target: str | None = None,
                   details: dict[str, Any] | None = None) -> None:
    conn.execute(
        "INSERT INTO platform_audit_log (actor_email, action, target, details) VALUES (%s, %s, %s, %s)",
        (actor_email, action, target, Jsonb(details or {})),
    )


def platform_audit_entries(conn: psycopg.Connection, limit: int = 100) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT actor_email, action, target, details, at FROM platform_audit_log ORDER BY at DESC, id DESC LIMIT %s",
        (limit,),
    ).fetchall()


def create_platform_org(conn: psycopg.Connection, name: str) -> dict[str, Any] | None:
    with conn.transaction():
        return conn.execute(
            "INSERT INTO orgs (name) VALUES (%s) ON CONFLICT (name) DO NOTHING RETURNING id, name, created_at",
            (name,),
        ).fetchone()


def create_workspace_invitation(
    conn: psycopg.Connection, org_id: UUID, email: str, role: str, token_hash: str, actor: str,
) -> dict[str, Any]:
    with conn.transaction():
        expired = conn.execute(
            "UPDATE workspace_invitations SET revoked_at = now() WHERE org_id = %s AND email = %s"
            " AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at <= now()",
            (org_id, email.lower()),
        ).rowcount
        if expired:
            conn.execute(
                "INSERT INTO audit_log (org_id, actor, action, target, details)"
                " VALUES (%s, %s, 'member.invitation_expire', %s, %s)",
                (org_id, actor, email.lower(), Jsonb({"count": expired})),
            )
        row = conn.execute(
            "INSERT INTO workspace_invitations (org_id, email, role, token_hash, invited_by, expires_at)"
            " VALUES (%s, %s, %s, %s, %s, now() + interval '7 days')"
            " RETURNING id, org_id, email, role, expires_at",
            (org_id, email.lower(), role, token_hash, actor),
        ).fetchone()
        conn.execute(
            "INSERT INTO audit_log (org_id, actor, action, target, details)"
            " VALUES (%s, %s, 'member.invite', %s, %s)",
            (org_id, actor, email.lower(), Jsonb({"role": role, "invitation_id": str(row["id"])})),
        )
        return row


def platform_invitations(conn: psycopg.Connection, org_id: UUID) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT id, email, role, invited_by, created_at, expires_at, accepted_at, revoked_at"
        " FROM workspace_invitations WHERE org_id = %s ORDER BY created_at DESC LIMIT 100",
        (org_id,),
    ).fetchall()


def revoke_workspace_invitation(conn: psycopg.Connection, invitation_id: UUID, actor: str) -> dict[str, Any] | None:
    with conn.transaction():
        row = conn.execute(
            "UPDATE workspace_invitations SET revoked_at = now() WHERE id = %s AND accepted_at IS NULL"
            " AND revoked_at IS NULL RETURNING org_id, email",
            (invitation_id,),
        ).fetchone()
        if row:
            conn.execute(
                "INSERT INTO audit_log (org_id, actor, action, target)"
                " VALUES (%s, %s, 'member.invitation_revoke', %s)",
                (row["org_id"], actor, row["email"]),
            )
        return row


def accept_workspace_invitation(conn: psycopg.Connection, token_hash: str) -> dict[str, Any] | None:
    with conn.transaction():
        invitation = conn.execute(
            "UPDATE workspace_invitations SET accepted_at = now() WHERE token_hash = %s"
            " AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at > now()"
            " RETURNING id, org_id, email, role, invited_by",
            (token_hash,),
        ).fetchone()
        if not invitation:
            return None
        conn.execute(
            "INSERT INTO workspace_members (org_id, email, role, invited_by) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (org_id, email) DO UPDATE SET role = EXCLUDED.role, invited_by = EXCLUDED.invited_by,"
            " created_at = now(), revoked_at = NULL",
            (invitation["org_id"], invitation["email"], invitation["role"], invitation["invited_by"]),
        )
        conn.execute(
            "INSERT INTO audit_log (org_id, actor, action, target, details)"
            " VALUES (%s, %s, 'member.accept', %s, %s)",
            (invitation["org_id"], f"user:{invitation['email']}", invitation["email"],
             Jsonb({"invitation_id": str(invitation["id"]), "role": invitation["role"]})),
        )
        return invitation


def list_audit(conn: psycopg.Connection, org_id: UUID, limit: int, offset: int) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT actor, action, target, details, at FROM audit_log WHERE org_id = %s"
        " ORDER BY at DESC, id DESC LIMIT %s OFFSET %s",
        (org_id, limit, offset),
    ).fetchall()


def call_storage(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> dict[str, Any] | None:
    """The call's recording key ({'recording_key': None} without one); None if the call is not in this org."""
    return conn.execute(
        "SELECT recording_key FROM calls WHERE id = %s AND org_id = %s", (call_id, org_id)
    ).fetchone()


def delete_call(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> bool:
    """Delete the call row; segments and insights go with it (ON DELETE CASCADE)."""
    with conn.transaction():
        return conn.execute(
            "DELETE FROM calls WHERE id = %s AND org_id = %s", (call_id, org_id)
        ).rowcount == 1


def expired_calls(conn: psycopg.Connection, days: int, limit: int = 100) -> list[dict[str, Any]]:
    """Calls older than `days`, across all orgs. Jobs being processed are left for the next round."""
    return conn.execute(
        "SELECT id, org_id FROM calls WHERE created_at < now() - make_interval(days => %s)"
        " AND status <> 'processing' ORDER BY created_at LIMIT %s",
        (days, limit),
    ).fetchall()


def org_competitors(conn: psycopg.Connection, org_id: UUID) -> tuple[str, ...]:
    row = conn.execute("SELECT competitors FROM orgs WHERE id = %s", (org_id,)).fetchone()
    return tuple(row["competitors"]) if row else ()


def set_org_competitors(conn: psycopg.Connection, org_id: UUID, competitors: list[str]) -> None:
    with conn.transaction():
        conn.execute("UPDATE orgs SET competitors = %s WHERE id = %s", (competitors, org_id))


def add_comment(
    conn: psycopg.Connection, org_id: UUID, call_id: UUID, segment_idx: int, author: str, subject: str, body: str,
) -> dict[str, Any] | None:
    """A comment on one line of this org's call; None if the call or line doesn't exist."""
    with conn.transaction():
        ok = conn.execute(
            "SELECT 1 FROM segments s JOIN calls c ON c.id = s.call_id WHERE c.id = %s AND c.org_id = %s AND s.idx = %s",
            (call_id, org_id, segment_idx),
        ).fetchone()
        if not ok:
            return None
        row = conn.execute(
            "INSERT INTO call_comments (org_id, call_id, segment_idx, author, author_subject, body)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " RETURNING id, segment_idx AS segment_id, author, author_subject, body, created_at",
            (org_id, call_id, segment_idx, author, subject, body),
        ).fetchone()
        audit(conn, org_id, author, "comment.create", str(call_id), {"comment": str(row["id"])})
    return row


def delete_comment(
    conn: psycopg.Connection, org_id: UUID, call_id: UUID, comment_id: UUID, actor: str, subject: str, admin: bool,
) -> bool | None:
    """True if deleted; None if there's no such comment; False if it is someone else's and actor isn't an admin."""
    with conn.transaction():
        row = conn.execute("SELECT author_subject FROM call_comments WHERE id = %s AND call_id = %s AND org_id = %s",
                           (comment_id, call_id, org_id)).fetchone()
        if row is None:
            return None
        if row["author_subject"] != subject and not admin:
            return False
        conn.execute("DELETE FROM call_comments WHERE id = %s", (comment_id,))
        audit(conn, org_id, actor, "comment.delete", str(call_id), {"comment": str(comment_id)})
    return True


DEAL_QUIET_DAYS = 14  # a deal with no call for this long is flagged


def create_deal(conn: psycopg.Connection, org_id: UUID, name: str, stage: str | None, amount: float | None,
                actor: str) -> dict[str, Any]:
    with conn.transaction():
        row = conn.execute("INSERT INTO deals (org_id, name, stage, amount) VALUES (%s, %s, %s, %s)"
                           " RETURNING id, name, stage, amount, source", (org_id, name, stage, amount)).fetchone()
        audit(conn, org_id, actor, "deal.create", str(row["id"]))
    return row


def upsert_crm_deals(conn: psycopg.Connection, org_id: UUID, source: str, deals: list[dict[str, Any]], actor: str
                     ) -> dict[str, int]:
    """Insert or update deals from a CRM by their CRM id. Returns {"created": n, "updated": m}."""
    created = 0
    with conn.transaction():
        for d in deals:
            row = conn.execute(
                "INSERT INTO deals (org_id, name, stage, amount, source, crm_ref) VALUES (%s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (org_id, source, crm_ref) WHERE crm_ref IS NOT NULL DO UPDATE SET name = EXCLUDED.name,"
                " stage = EXCLUDED.stage, amount = EXCLUDED.amount, updated_at = now()"
                " RETURNING (xmax = 0) AS inserted",
                (org_id, d["name"], d["stage"], d["amount"], source, d["crm_ref"]),
            ).fetchone()
            created += row["inserted"]
        counts = {"created": created, "updated": len(deals) - created}
        audit(conn, org_id, actor, "deal.sync", source, counts)
    return counts


def _risks(deal: dict[str, Any], now: Any) -> list[str]:
    if not deal["calls"]:
        return ["No calls yet"]
    risks = []
    quiet = (now - deal["last_call_at"]).days
    if quiet >= DEAL_QUIET_DAYS:
        risks.append(f"No call in {quiet} days")
    kinds = set(deal.pop("last_kinds") or [])
    if "no_next_step" in kinds:
        risks.append("Last call ended without a next step")
    if "pricing_objection" in kinds:
        risks.append("Pricing concern on the last call")
    if "competitor_mention" in kinds:
        risks.append("A competitor came up on the last call")
    return risks


_DEALS_SQL = (
    "SELECT d.id, d.name, d.stage, d.amount::float AS amount, d.source, d.crm_ref, now() AS now,"
    " count(c.id) AS calls, max(c.created_at) AS last_call_at,"
    " round(avg((c.stats->>'score')::int))::int AS avg_score,"
    " (SELECT array_agg(DISTINCT i.kind) FROM insights i WHERE i.call_id = (SELECT c2.id FROM calls c2"
    "   WHERE c2.deal_id = d.id AND c2.status = 'done' ORDER BY c2.created_at DESC LIMIT 1)) AS last_kinds"
    " FROM deals d LEFT JOIN calls c ON c.deal_id = d.id AND c.status = 'done'"
    " WHERE d.org_id = %s {extra} GROUP BY d.id ORDER BY last_call_at DESC NULLS LAST, d.name"
)


def list_deals(conn: psycopg.Connection, org_id: UUID, deal_id: UUID | None = None) -> list[dict[str, Any]]:
    """Deals with call count, last call, average score and warnings (`risks`), most recently active first."""
    extra, params = ("AND d.id = %s", (org_id, deal_id)) if deal_id else ("", (org_id,))
    rows = conn.execute(_DEALS_SQL.format(extra=extra), params).fetchall()
    for r in rows:
        r["risks"] = _risks(r, r.pop("now"))
    return rows


def get_deal(conn: psycopg.Connection, org_id: UUID, deal_id: UUID) -> dict[str, Any] | None:
    rows = list_deals(conn, org_id, deal_id)
    if not rows:
        return None
    deal = rows[0]
    deal["call_list"] = conn.execute(
        "SELECT id, external_id, status, created_at, duration_s, summary, (stats->>'score')::int AS score"
        " FROM calls WHERE deal_id = %s AND org_id = %s ORDER BY created_at DESC", (deal_id, org_id)).fetchall()
    return deal


def link_call_to_deal(conn: psycopg.Connection, org_id: UUID, call_id: UUID, deal_id: UUID | None, actor: str
                      ) -> dict[str, Any] | None:
    """Set (or clear, with None) a call's deal. Returns the deal row ({} when cleared); None if the call
    or deal isn't this org's."""
    with conn.transaction():
        deal: dict[str, Any] = {}
        if deal_id is not None:
            deal = conn.execute("SELECT id, name, source, crm_ref FROM deals WHERE id = %s AND org_id = %s",
                                (deal_id, org_id)).fetchone()
            if deal is None:
                return None
        updated = conn.execute("UPDATE calls SET deal_id = %s, crm_note_ref = NULL WHERE id = %s AND org_id = %s",
                               (deal_id, call_id, org_id)).rowcount
        if not updated:
            return None
        audit(conn, org_id, actor, "call.deal", str(call_id), {"deal": str(deal_id) if deal_id else None})
    return deal


def call_deal_stage(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> str | None:
    row = conn.execute(
        "SELECT d.stage FROM calls c JOIN deals d ON d.id = c.deal_id"
        " WHERE c.org_id = %s AND c.id = %s", (org_id, call_id),
    ).fetchone()
    return row["stage"] if row else None


def org_stage_playbooks(conn: psycopg.Connection, org_id: UUID) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT stage, playbook, version FROM org_stage_playbooks WHERE org_id = %s ORDER BY stage_key", (org_id,)
    ).fetchall()
    return [{**row["playbook"], "stage": row["stage"], "version": row["version"]} for row in rows]


def org_stage_playbook(conn: psycopg.Connection, org_id: UUID, stage: str | None) -> dict[str, Any] | None:
    if not stage or not stage.strip():
        return None
    row = conn.execute(
        "SELECT playbook, version FROM org_stage_playbooks WHERE org_id = %s AND stage_key = lower(btrim(%s))",
        (org_id, stage),
    ).fetchone()
    return {**row["playbook"], "version": row["version"]} if row else None


def set_org_stage_playbook(
    conn: psycopg.Connection, org_id: UUID, stage: str, playbook: dict[str, Any],
) -> dict[str, Any]:
    row = conn.execute(
        "UPDATE orgs SET scorecard_playbook_version = scorecard_playbook_version + 1"
        " WHERE id = %s RETURNING scorecard_playbook_version", (org_id,),
    ).fetchone()
    version = row["scorecard_playbook_version"]
    conn.execute(
        "INSERT INTO org_stage_playbooks (org_id, stage_key, stage, playbook, version)"
        " VALUES (%s, lower(btrim(%s)), btrim(%s), %s, %s)"
        " ON CONFLICT (org_id, stage_key) DO UPDATE SET stage = EXCLUDED.stage, playbook = EXCLUDED.playbook,"
        " version = EXCLUDED.version, updated_at = now()",
        (org_id, stage, stage, Jsonb(playbook), version),
    )
    return {**playbook, "stage": stage.strip(), "version": version}


def delete_org_stage_playbook(conn: psycopg.Connection, org_id: UUID, stage: str) -> bool:
    deleted = conn.execute(
        "DELETE FROM org_stage_playbooks WHERE org_id = %s AND stage_key = lower(btrim(%s)) RETURNING stage_key",
        (org_id, stage),
    ).fetchone()
    if deleted:
        conn.execute(
            "UPDATE orgs SET scorecard_playbook_version = scorecard_playbook_version + 1 WHERE id = %s", (org_id,)
        )
    return deleted is not None


def set_crm_note(conn: psycopg.Connection, call_id: UUID, note_ref: str) -> None:
    with conn.transaction():
        conn.execute("UPDATE calls SET crm_note_ref = %s WHERE id = %s", (note_ref, call_id))


def org_trackers(conn: psycopg.Connection, org_id: UUID) -> list[dict[str, Any]]:
    row = conn.execute("SELECT trackers FROM orgs WHERE id = %s", (org_id,)).fetchone()
    return row["trackers"] if row else []


def set_org_trackers(conn: psycopg.Connection, org_id: UUID, trackers: list[dict[str, Any]]) -> None:
    with conn.transaction():
        conn.execute("UPDATE orgs SET trackers = %s WHERE id = %s", (Jsonb(trackers), org_id))


def connector_secret(conn: psycopg.Connection, org_id: UUID, name: str) -> str | None:
    """The secret a connector's webhooks are signed with: the org's own for "generic", else the one
    the other system issued (e.g. Zoom's Secret Token). None if the org or the secret doesn't exist."""
    row = conn.execute("SELECT webhook_secret, connector_secrets FROM orgs WHERE id = %s", (org_id,)).fetchone()
    if row is None:
        return None
    return row["webhook_secret"] if name == "generic" else row["connector_secrets"].get(name)


def set_connector_secret(conn: psycopg.Connection, org_id: UUID, name: str, secret: str | None, actor: str) -> None:
    with conn.transaction():
        if secret:
            conn.execute("UPDATE orgs SET connector_secrets = connector_secrets || %s WHERE id = %s",
                         (Jsonb({name: secret}), org_id))
        else:
            conn.execute("UPDATE orgs SET connector_secrets = connector_secrets - %s WHERE id = %s", (name, org_id))
        audit(conn, org_id, actor, "connector.secret_set" if secret else "connector.secret_removed", name)


def configured_connectors(conn: psycopg.Connection, org_id: UUID) -> list[str]:
    row = conn.execute("SELECT connector_secrets FROM orgs WHERE id = %s", (org_id,)).fetchone()
    return sorted(row["connector_secrets"]) if row else []


def save_google_connection(conn: psycopg.Connection, org_id: UUID, actor: str, encrypted_token: str) -> None:
    with conn.transaction():
        conn.execute(
            "INSERT INTO google_connections (org_id, actor, refresh_token) VALUES (%s, %s, %s)"
            " ON CONFLICT (org_id, actor) DO UPDATE SET refresh_token = EXCLUDED.refresh_token, last_error = NULL",
            (org_id, actor, encrypted_token),
        )
        audit(conn, org_id, actor, "connector.google_connected", actor)


def google_connections(conn: psycopg.Connection, org_id: UUID | None = None) -> list[dict[str, Any]]:
    """One org's connections (for the UI, without tokens), or every org's with tokens (for the worker)."""
    if org_id is not None:
        return conn.execute(
            "SELECT id, actor, created_at, last_synced_at, last_error FROM google_connections"
            " WHERE org_id = %s ORDER BY created_at", (org_id,),
        ).fetchall()
    return conn.execute("SELECT id, org_id, actor, refresh_token FROM google_connections ORDER BY created_at").fetchall()


def delete_google_connection(conn: psycopg.Connection, org_id: UUID, connection_id: UUID, actor: str
                             ) -> dict[str, Any] | None:
    """Remove one of this org's connections; returns it (with its token, to revoke) or None."""
    with conn.transaction():
        row = conn.execute(
            "DELETE FROM google_connections WHERE id = %s AND org_id = %s RETURNING actor, refresh_token",
            (connection_id, org_id),
        ).fetchone()
        if row:
            audit(conn, org_id, actor, "connector.google_disconnected", row["actor"])
    return row


def mark_google_sync(conn: psycopg.Connection, connection_id: UUID, error: str | None) -> None:
    with conn.transaction():
        conn.execute("UPDATE google_connections SET last_synced_at = now(), last_error = %s WHERE id = %s",
                     (error, connection_id))


def has_source_ref(conn: psycopg.Connection, org_id: UUID, source: str, ref: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM calls WHERE org_id = %s AND source = %s AND source_ref = %s", (org_id, source, ref)
    ).fetchone() is not None


def claim_job(conn: psycopg.Connection) -> dict[str, Any] | None:
    """Atomically take the oldest queued (or stale) audio job; safe with several workers."""
    with conn.transaction():
        return conn.execute(
            "UPDATE calls SET status = 'processing', claimed_at = clock_timestamp(), claim_heartbeat_at = clock_timestamp(), error = NULL, import_failure_code = NULL"
            " WHERE id = (SELECT id FROM calls"
            "   WHERE status = 'queued'"
            f"     OR (status = 'processing' AND COALESCE(claim_heartbeat_at, claimed_at) < clock_timestamp() - interval '{STALE_CLAIM}')"
            "   ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)"
            " RETURNING id, org_id, external_id, source, recording_key, recording_url, speaker_names, rep_speaker, claimed_at"
        ).fetchone()


def renew_job(conn: psycopg.Connection, call_id: UUID, claimed_at: datetime) -> bool:
    """Refresh only a still-live attempt. An expired or stolen lease cannot be revived."""
    with conn.transaction():
        conn.execute("SET LOCAL statement_timeout = '5s'")
        return bool(conn.execute(
            "UPDATE calls SET claim_heartbeat_at = clock_timestamp()"
            f" WHERE id = %s AND status = 'processing' AND claimed_at = %s AND {FRESH_CLAIM}",
            (call_id, claimed_at),
        ).rowcount)


def complete_job(
    conn: psycopg.Connection, call_id: UUID, claimed_at: datetime, transcript: Transcript, report: CallReport,
    rep_speaker: str | None = None,
) -> bool:
    with conn.transaction():
        updated = conn.execute(
            "UPDATE calls SET status = 'done', duration_s = %s, summary = %s, talk_share = %s, rep_speaker = %s,"
            " stats = %s, claimed_at = NULL, claim_heartbeat_at = NULL, recording_url = CASE WHEN source = 'zoom' THEN NULL ELSE recording_url END"
            f" WHERE id = %s AND status = 'processing' AND claimed_at = %s AND {FRESH_CLAIM}",
            (report.duration_s, report.summary, Jsonb(report.talk_share), rep_speaker, Jsonb(report.stats),
             call_id, claimed_at),
        )
        if not updated.rowcount:
            return False
        conn.execute("DELETE FROM segments WHERE call_id = %s", (call_id,))
        conn.execute("DELETE FROM insights WHERE call_id = %s", (call_id,))
        _insert_results(conn, call_id, transcript, report)
    return True


def load_transcript(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> tuple[Transcript, dict[str, Any]] | None:
    """The stored transcript of a call in this org, plus its row (status, external_id, rep_speaker)."""
    call = conn.execute(
        "SELECT id, external_id, status, rep_speaker, duration_s, stats FROM calls WHERE id = %s AND org_id = %s", (call_id, org_id)
    ).fetchone()
    if call is None:
        return None
    rows = conn.execute(
        "SELECT idx, start_s, speaker, text FROM segments WHERE call_id = %s ORDER BY idx", (call_id,)
    ).fetchall()
    segments = [Segment(r["idx"], r["start_s"], r["speaker"], r["text"]) for r in rows]
    gaps = [AudioGap(g["start_s"], g["end_s"]) for g in (call["stats"] or {}).get("unclear_audio", [])]
    return Transcript(call["external_id"] or str(call_id), segments, media_duration_s=call["duration_s"],
                      unclear_audio=gaps), call


def replace_analysis(
    conn: psycopg.Connection, call_id: UUID, transcript: Transcript, report: CallReport, rep_speaker: str | None
) -> None:
    """Store a fresh analysis (and possibly renamed speakers) for an existing call, atomically."""
    with conn.transaction():
        conn.execute(
            "UPDATE calls SET summary = %s, talk_share = %s, duration_s = %s, rep_speaker = %s, stats = %s WHERE id = %s",
            (report.summary, Jsonb(report.talk_share), report.duration_s, rep_speaker, Jsonb(report.stats), call_id),
        )
        conn.execute("DELETE FROM segments WHERE call_id = %s", (call_id,))
        conn.execute("DELETE FROM insights WHERE call_id = %s", (call_id,))
        _insert_results(conn, call_id, transcript, report)


def request_reanalysis(conn: psycopg.Connection, org_id: UUID) -> int:
    """Mark every finished call in the org for re-analysis. Returns how many were marked."""
    with conn.transaction():
        return conn.execute(
            "UPDATE calls SET reanalyze_requested_at = now() WHERE org_id = %s AND status = 'done'", (org_id,)
        ).rowcount


def pending_reanalysis(conn: psycopg.Connection, org_id: UUID) -> int:
    return conn.execute(
        "SELECT count(*) AS n FROM calls WHERE org_id = %s AND reanalyze_requested_at IS NOT NULL", (org_id,)
    ).fetchone()["n"]


def claim_reanalysis(conn: psycopg.Connection, org_id: UUID) -> UUID | None:
    """Take one marked call (each call goes to exactly one runner, even with several API processes)."""
    with conn.transaction():
        row = conn.execute(
            "UPDATE calls SET reanalyze_requested_at = NULL WHERE id = ("
            " SELECT id FROM calls WHERE org_id = %s AND reanalyze_requested_at IS NOT NULL"
            " ORDER BY reanalyze_requested_at, id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id",
            (org_id,),
        ).fetchone()
    return row["id"] if row else None


def fail_job(
    conn: psycopg.Connection, call_id: UUID, claimed_at: datetime, error: str, failure_code: str,
) -> None:
    with conn.transaction():
        conn.execute(
            "UPDATE calls SET status = 'failed', error = %s, import_failure_code = %s, claimed_at = NULL, claim_heartbeat_at = NULL"
            f" WHERE id = %s AND status = 'processing' AND claimed_at = %s AND {FRESH_CLAIM}",
            (error[:2000], failure_code, call_id, claimed_at),
        )


def refresh_zoom_import(conn, org_id: UUID, source_ref: str, signed_at_ms: int, url: str) -> UUID | None:
    """Requeue exactly one failed import when a newer verified Zoom delivery supplies a changed URL."""
    row = conn.execute(
        "UPDATE calls SET recording_url = %s, zoom_delivery_at_ms = %s, status = 'queued', "
        "claimed_at = NULL, claim_heartbeat_at = NULL, error = NULL, import_failure_code = NULL "
        "WHERE org_id = %s AND source = 'zoom' AND source_ref = %s "
        "AND status = 'failed' AND import_failure_code = 'source_unavailable' "
        "AND recording_key IS NULL AND recording_url IS DISTINCT FROM %s "
        "AND zoom_delivery_at_ms < %s RETURNING id",
        (url, signed_at_ms, org_id, source_ref, url, signed_at_ms),
    ).fetchone()
    return row["id"] if row else None


def retry_import(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> bool:
    """Requeue the existing call once, preserving its import source and identifier."""
    return bool(conn.execute(
        "UPDATE calls SET status = 'queued', claimed_at = NULL, claim_heartbeat_at = NULL, error = NULL, import_failure_code = NULL"
        " WHERE id = %s AND org_id = %s AND status = 'failed'"
        " AND (recording_key IS NOT NULL OR recording_url IS NOT NULL)"
        " AND NOT (source = 'zoom' AND import_failure_code IS NOT DISTINCT FROM 'source_unavailable' AND recording_key IS NULL)",
        (call_id, org_id),
    ).rowcount)


def list_imports(
    conn: psycopg.Connection, org_id: UUID, status: str | None, limit: int, offset: int,
) -> list[dict[str, Any]]:
    where, params = _call_filters(org_id, None, status)
    return conn.execute(
        "SELECT c.id, c.external_id, c.source, c.status, c.created_at, c.import_failure_code AS failure_code,"
        " c.stats->>'transcription_status' AS transcription_status,"
        " c.status = 'failed' AND c.source = 'zoom' AND c.recording_key IS NULL"
        " AND c.import_failure_code IS NOT DISTINCT FROM 'source_unavailable' AS needs_fresh_source,"
        " COALESCE(c.source_ref LIKE 'zoom-recording:%%', false) AS can_resume_from_zoom,"
        " c.status = 'failed' AND (c.recording_key IS NOT NULL OR c.recording_url IS NOT NULL)"
        " AND NOT (c.source = 'zoom' AND c.import_failure_code IS NOT DISTINCT FROM 'source_unavailable'"
        " AND c.recording_key IS NULL) AS can_retry"
        f" FROM calls c WHERE {' AND '.join(where)} ORDER BY c.created_at DESC, c.id LIMIT %s OFFSET %s",
        (*params, limit, offset),
    ).fetchall()


def import_history(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> dict[str, Any] | None:
    rows = conn.execute(
        "SELECT e.status, e.failure_code, e.occurred_at"
        " FROM calls c LEFT JOIN LATERAL ("
        "   SELECT id, status, failure_code, occurred_at FROM call_import_events"
        "   WHERE call_id = c.id ORDER BY id DESC LIMIT 101"
        " ) e ON true WHERE c.id = %s AND c.org_id = %s ORDER BY e.id DESC",
        (call_id, org_id),
    ).fetchall()
    if not rows:
        return None
    # Calls imported before tracking have a list status but may have no recorded timeline.
    return {"events": rows[:100] if rows[0]["occurred_at"] is not None else [], "has_older": len(rows) > 100}


def _call_filters(org_id: UUID, query: str | None, status: str | None, days: int | None = None
                  ) -> tuple[list[str], list[Any]]:
    """SQL conditions on `calls c` shared by the call list and the CSV export."""
    where, params = ["c.org_id = %s"], [org_id]
    if status:
        where.append("c.status = %s")
        params.append(status)
    if days:
        where.append("c.created_at >= now() - make_interval(days => %s)")
        params.append(days)
    if query:
        # shortcut: ILIKE scans every segment; add a trigram or full-text index when orgs hold many calls.
        pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(c.external_id ILIKE %s OR EXISTS (SELECT 1 FROM segments s WHERE s.call_id = c.id AND s.text ILIKE %s))")
        params += [pattern, pattern]
    return where, params


def export_rows(conn: psycopg.Connection, org_id: UUID, query: str | None = None, status: str | None = None,
                days: int | None = None, source: str | None = None, rep: str | None = None,
                from_date: str | None = None, to_date: str | None = None,
                severity: str | None = None, tracker_pattern: str | None = None) -> list[dict[str, Any]]:
    """One row per insight (calls without insights get one empty row), oldest call first."""
    where, params = _call_filters(org_id, query, status, days)
    if source:
        where.append("c.source = %s")
        params.append(source)
    if rep:
        where.append("c.rep_speaker = %s")
        params.append(rep)
    if from_date:
        where.append("c.created_at >= %s::date")
        params.append(from_date)
    if to_date:
        where.append("c.created_at < %s::date + interval '1 day'")
        params.append(to_date)
    if severity:
        where.append("EXISTS (SELECT 1 FROM insights si WHERE si.call_id = c.id AND si.severity = %s)")
        params.append(severity)
        where.append("i.severity = %s")
        params.append(severity)
    if tracker_pattern:
        where.append("EXISTS (SELECT 1 FROM segments st WHERE st.call_id = c.id AND st.text ~* %s)")
        params.append(tracker_pattern)
    return conn.execute(
        "SELECT c.id, c.external_id, c.created_at, c.source, c.status, c.duration_s,"
        " c.stats->>'transcription_status' AS transcription_status, c.stats->'unclear_audio' AS unclear_audio,"
        " i.severity, i.kind, i.title, i.detail, i.evidence"
        " FROM calls c LEFT JOIN insights i ON i.call_id = c.id"
        f" WHERE {' AND '.join(where)} ORDER BY c.created_at, c.id, i.idx",
        params,
    ).fetchall()


_MISSING_EMBEDDING = (
    "EXISTS (SELECT 1 FROM segments s WHERE s.call_id = c.id AND NOT EXISTS ("
    "SELECT 1 FROM segment_embeddings e WHERE e.call_id = s.call_id AND e.idx = s.idx AND e.model = %s))"
)


def call_to_embed(conn: psycopg.Connection, model: str) -> UUID | None:
    """A finished call with lines not yet embedded by `model`, newest first."""
    row = conn.execute(
        f"SELECT c.id FROM calls c WHERE c.status = 'done' AND {_MISSING_EMBEDDING}"
        " ORDER BY c.created_at DESC, c.id LIMIT 1",
        (model,),
    ).fetchone()
    return row["id"] if row else None


def call_to_embed_for_org(conn: psycopg.Connection, org_id: UUID, model: str) -> UUID | None:
    """A finished call for one org with lines not yet embedded by `model`, newest first."""
    row = conn.execute(
        f"SELECT c.id FROM calls c WHERE c.org_id = %s AND c.status = 'done' AND {_MISSING_EMBEDDING}"
        " ORDER BY c.created_at DESC, c.id LIMIT 1",
        (org_id, model),
    ).fetchone()
    return row["id"] if row else None


def orgs_with_gemini_key(conn: psycopg.Connection) -> list[UUID]:
    """Organizations that have an encrypted Gemini API key stored."""
    return [
        row["id"]
        for row in conn.execute("SELECT id FROM orgs WHERE gemini_api_key_enc IS NOT NULL").fetchall()
    ]


def segments_to_embed(conn: psycopg.Connection, call_id: UUID, model: str) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT s.idx, s.text FROM segments s WHERE s.call_id = %s AND NOT EXISTS ("
        " SELECT 1 FROM segment_embeddings e WHERE e.call_id = s.call_id AND e.idx = s.idx AND e.model = %s)"
        " ORDER BY s.idx",
        (call_id, model),
    ).fetchall()


def _vector(values: list[float]) -> str:
    return "[" + ",".join(map(repr, values)) + "]"  # pgvector's text form; avoids a client dependency


def save_embeddings(conn: psycopg.Connection, call_id: UUID, model: str, rows: list[tuple[int, list[float]]]) -> None:
    # The segment may have been replaced (re-analysis) or deleted meanwhile: insert only where it still
    # exists, and let a second worker that embedded the same call win the conflict.
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO segment_embeddings (call_id, idx, model, embedding)"
            " SELECT call_id, idx, %s, %s::vector FROM segments WHERE call_id = %s AND idx = %s"
            " ON CONFLICT DO NOTHING",
            [(model, _vector(vec), call_id, idx) for idx, vec in rows],
        )


def semantic_search(conn: psycopg.Connection, org_id: UUID, model: str, query_vector: list[float], limit: int
                    ) -> dict[str, Any]:
    """Transcript lines closest in meaning to the query, plus how many calls are still being indexed."""
    vec = _vector(query_vector)
    # shortcut: exact scan of the org's vectors (fine to ~100k lines); add an HNSW index on a
    # fixed-size column once one model is settled and orgs grow past that.
    results = conn.execute(
        "SELECT s.call_id, c.external_id AS call_name, c.created_at, s.idx, s.start_s, s.speaker, s.text,"
        " 1 - (e.embedding <=> %s::vector) AS score"
        " FROM segment_embeddings e JOIN segments s USING (call_id, idx) JOIN calls c ON c.id = s.call_id"
        " WHERE c.org_id = %s AND e.model = %s ORDER BY e.embedding <=> %s::vector LIMIT %s",
        (vec, org_id, model, vec, limit),
    ).fetchall()
    pending = conn.execute(
        f"SELECT count(*) AS n FROM calls c WHERE c.org_id = %s AND c.status = 'done' AND {_MISSING_EMBEDDING}",
        (org_id, model),
    ).fetchone()["n"]
    return {"results": results, "calls_pending": pending}


def list_calls(
    conn: psycopg.Connection, org_id: UUID, limit: int, offset: int,
    query: str | None = None, status: str | None = None,
    source: str | None = None, rep: str | None = None,
    from_date: str | None = None, to_date: str | None = None,
    severity: str | None = None, tracker_pattern: str | None = None,
) -> list[dict[str, Any]]:
    """Newest first, with insight counts per severity. `query` matches the call name or anything said."""
    where, params = _call_filters(org_id, query, status)
    if source:
        where.append("c.source = %s")
        params.append(source)
    if rep:
        where.append("c.rep_speaker = %s")
        params.append(rep)
    if from_date:
        where.append("c.created_at >= %s::date")
        params.append(from_date)
    if to_date:
        where.append("c.created_at < %s::date + interval '1 day'")
        params.append(to_date)
    if severity:
        where.append("EXISTS (SELECT 1 FROM insights si WHERE si.call_id = c.id AND si.severity = %s)")
        params.append(severity)
    if tracker_pattern:
        where.append("EXISTS (SELECT 1 FROM segments st WHERE st.call_id = c.id AND st.text ~* %s)")
        params.append(tracker_pattern)
    return conn.execute(
        "SELECT c.id, c.external_id, c.source, c.status, c.duration_s, c.created_at, c.rep_speaker,"
        " c.stats->>'transcription_status' AS transcription_status,"
        " (c.stats->>'score')::int AS score, count(i.*) AS insight_count,"
        " count(i.*) FILTER (WHERE i.severity = 'high') AS high_count,"
        " count(i.*) FILTER (WHERE i.severity = 'medium') AS medium_count"
        " FROM calls c LEFT JOIN insights i ON i.call_id = c.id"
        f" WHERE {' AND '.join(where)}"
        " GROUP BY c.id ORDER BY c.created_at DESC, c.id LIMIT %s OFFSET %s",
        (*params, limit, offset),
    ).fetchall()


def review_assignees(conn: psycopg.Connection, org_id: UUID, actor: str) -> list[str]:
    """Workspace members who have signed in under a domain still allowed for this org."""
    rows = conn.execute(
        "SELECT DISTINCT a.actor FROM audit_log a JOIN org_domains d"
        " ON d.org_id = a.org_id AND d.domain = split_part(a.target, '@', -1)"
        " WHERE a.org_id = %s AND a.action = 'user.sign_in' AND a.actor = 'user:' || a.target"
        " ORDER BY a.actor",
        (org_id,),
    ).fetchall()
    return [actor, *(row["actor"] for row in rows if row["actor"] != actor)]


def list_reviews(
    conn: psycopg.Connection, org_id: UUID, actor: str, view: str, limit: int, offset: int,
) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT c.id, c.external_id, c.created_at, c.review_assignee AS assignee,"
        " c.review_due_on AS due_on, c.reviewed_at, c.reviewed_by, flags.high_count, flags.medium_count"
        " FROM calls c CROSS JOIN LATERAL ("
        "   SELECT count(*) FILTER (WHERE severity = 'high') AS high_count,"
        "          count(*) FILTER (WHERE severity = 'medium') AS medium_count"
        "   FROM insights WHERE call_id = c.id AND severity IN ('high', 'medium')"
        " ) flags"
        " WHERE c.org_id = %s AND c.status = 'done'"
        " AND (c.reviewed_at IS NOT NULL) = %s AND (NOT %s OR c.review_assignee = %s)"
        " AND (flags.high_count + flags.medium_count > 0 OR c.review_assignee IS NOT NULL"
        "      OR c.review_due_on IS NOT NULL OR c.reviewed_at IS NOT NULL)"
        " ORDER BY c.reviewed_at DESC NULLS LAST, c.review_due_on NULLS LAST,"
        " flags.high_count DESC, flags.medium_count DESC, c.created_at DESC, c.id"
        " LIMIT %s OFFSET %s",
        (org_id, view == "reviewed", view == "mine", actor, limit, offset),
    ).fetchall()


def update_review(
    conn: psycopg.Connection, org_id: UUID, call_id: UUID, actor: str, changes: dict[str, Any],
) -> dict[str, Any] | None:
    """Apply only supplied fields, so independent edits do not overwrite each other."""
    reviewed = changes.get("reviewed", False)
    return conn.execute(
        "UPDATE calls SET"
        " review_assignee = CASE WHEN %s THEN %s ELSE review_assignee END,"
        " review_due_on = CASE WHEN %s THEN %s ELSE review_due_on END,"
        " reviewed_at = CASE WHEN NOT %s THEN reviewed_at"
        "                    WHEN %s THEN COALESCE(reviewed_at, now()) END,"
        " reviewed_by = CASE WHEN NOT %s THEN reviewed_by"
        "                    WHEN %s THEN COALESCE(reviewed_by, %s) END"
        " WHERE id = %s AND org_id = %s AND status = 'done'"
        " RETURNING review_assignee AS assignee, review_due_on AS due_on, reviewed_at, reviewed_by",
        (
            "assignee" in changes, changes.get("assignee"), "due_on" in changes, changes.get("due_on"),
            "reviewed" in changes, reviewed, "reviewed" in changes, reviewed, actor, call_id, org_id,
        ),
    ).fetchone()


def get_call(conn: psycopg.Connection, org_id: UUID, call_id: UUID) -> dict[str, Any] | None:
    """The stored call in the same shape as CallReport.to_dict(), plus id, timestamps and segments."""
    call = conn.execute(
        "SELECT id, external_id, source, status, error, duration_s, summary, talk_share, stats, created_at,"
        " rep_speaker, recording_key IS NOT NULL AS has_recording, deal_id, crm_note_ref,"
        " (SELECT name FROM deals WHERE deals.id = calls.deal_id) AS deal_name"
        " FROM calls WHERE id = %s AND org_id = %s",
        (call_id, org_id),
    ).fetchone()
    if call is None:
        return None
    segments = conn.execute(
        "SELECT idx AS id, start_s, speaker, text FROM segments WHERE call_id = %s ORDER BY idx", (call_id,)
    ).fetchall()
    insights = conn.execute(
        "SELECT kind, title, detail, severity, evidence FROM insights WHERE call_id = %s ORDER BY idx",
        (call_id,),
    ).fetchall()
    comments = conn.execute(
        "SELECT id, segment_idx AS segment_id, author, author_subject, body, created_at FROM call_comments"
        " WHERE call_id = %s ORDER BY segment_idx, created_at", (call_id,),
    ).fetchall()
    playbook = (call["stats"] or {}).get("playbook") or {}
    reviews = list_call_playbook_reviews(conn, org_id, call_id, playbook["version"]) if playbook.get("version") else []
    return {
        "id": call["id"],
        "call_id": call["external_id"],
        "source": call["source"],
        "status": call["status"],
        "error": call["error"],
        "has_recording": call["has_recording"],
        "rep_speaker": call["rep_speaker"],
        "created_at": call["created_at"],
        "duration_s": call["duration_s"],
        "speakers": list(dict.fromkeys(s["speaker"] for s in segments)),
        "speaker_attribution": "unverified" if any(s["speaker"] == UNVERIFIED_SPEAKER for s in segments) else None,
        "transcription_status": (call["stats"] or {}).get("transcription_status"),
        "unclear_audio": (call["stats"] or {}).get("unclear_audio", []),
        "talk_share": call["talk_share"],
        "summary": call["summary"],
        "stats": call["stats"],
        "playbook_reviews": reviews,
        "insights": insights,
        "segments": segments,
        "comments": comments,
        "deal": {"id": call["deal_id"], "name": call["deal_name"], "crm_note_ref": call["crm_note_ref"]}
        if call["deal_id"] else None,
    }


def org_scorecard_weights(conn: psycopg.Connection, org_id: UUID) -> dict[str, int] | None:
    row = conn.execute("SELECT scorecard_weights FROM orgs WHERE id = %s", (org_id,)).fetchone()
    return row["scorecard_weights"] if row else None


def set_org_scorecard_weights(conn: psycopg.Connection, org_id: UUID, weights: dict[str, int] | None) -> None:
    conn.execute(
        "UPDATE orgs SET scorecard_weights = %s WHERE id = %s",
        (Jsonb(weights) if weights is not None else None, org_id),
    )


def org_scorecard_playbook(conn: psycopg.Connection, org_id: UUID) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT scorecard_playbook, scorecard_playbook_version FROM orgs WHERE id = %s", (org_id,)
    ).fetchone()
    if row is None or row["scorecard_playbook"] is None:
        return None
    return {**row["scorecard_playbook"], "version": row["scorecard_playbook_version"]}


def org_scorecard_playbook_version(conn: psycopg.Connection, org_id: UUID) -> int:
    row = conn.execute("SELECT scorecard_playbook_version FROM orgs WHERE id = %s", (org_id,)).fetchone()
    return row["scorecard_playbook_version"] if row else 0


def set_org_scorecard_playbook(
    conn: psycopg.Connection, org_id: UUID, playbook: dict[str, Any],
) -> dict[str, Any]:
    row = conn.execute(
        "UPDATE orgs SET scorecard_playbook = %s, scorecard_playbook_version = scorecard_playbook_version + 1"
        " WHERE id = %s RETURNING scorecard_playbook, scorecard_playbook_version",
        (Jsonb(playbook), org_id),
    ).fetchone()
    return {**row["scorecard_playbook"], "version": row["scorecard_playbook_version"]}


def clear_org_scorecard_playbook(conn: psycopg.Connection, org_id: UUID) -> int:
    row = conn.execute(
        "UPDATE orgs SET scorecard_playbook = NULL, scorecard_playbook_version = scorecard_playbook_version + 1"
        " WHERE id = %s RETURNING scorecard_playbook_version",
        (org_id,),
    ).fetchone()
    return row["scorecard_playbook_version"]


def list_call_playbook_reviews(
    conn: psycopg.Connection, org_id: UUID, call_id: UUID, version: int,
) -> list[dict[str, Any]]:
    return conn.execute(
        "SELECT criterion_key, rating, note, reviewed_by, updated_at FROM call_playbook_reviews"
        " WHERE org_id = %s AND call_id = %s AND playbook_version = %s ORDER BY criterion_key",
        (org_id, call_id, version),
    ).fetchall()


def save_call_playbook_review(
    conn: psycopg.Connection, org_id: UUID, call_id: UUID, version: int, criterion_key: str,
    rating: str, note: str, actor: str,
) -> dict[str, Any]:
    return conn.execute(
        "INSERT INTO call_playbook_reviews"
        " (org_id, call_id, playbook_version, criterion_key, rating, note, reviewed_by)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (call_id, playbook_version, criterion_key) DO UPDATE"
        " SET rating = EXCLUDED.rating, note = EXCLUDED.note, reviewed_by = EXCLUDED.reviewed_by, updated_at = now()"
        " RETURNING criterion_key, rating, note, reviewed_by, updated_at",
        (org_id, call_id, version, criterion_key, rating, note, actor),
    ).fetchone()


def delete_call_playbook_review(
    conn: psycopg.Connection, org_id: UUID, call_id: UUID, version: int, criterion_key: str,
) -> bool:
    return conn.execute(
        "DELETE FROM call_playbook_reviews WHERE org_id = %s AND call_id = %s"
        " AND playbook_version = %s AND criterion_key = %s",
        (org_id, call_id, version, criterion_key),
    ).rowcount == 1


def org_gemini_config(conn: psycopg.Connection, org_id: UUID) -> dict[str, str | None]:
    """Return this org's encrypted Gemini API key and optional model override."""
    row = conn.execute(
        "SELECT gemini_api_key_enc, gemini_model FROM orgs WHERE id = %s", (org_id,)
    ).fetchone()
    if row is None:
        return {"api_key_enc": None, "model": None}
    return {"api_key_enc": row["gemini_api_key_enc"], "model": row["gemini_model"]}


def set_org_gemini_config(
    conn: psycopg.Connection,
    org_id: UUID,
    api_key_enc: str | None,
    model: str | None,
    actor: str,
) -> None:
    """Persist this org's encrypted Gemini API key and model override."""
    with conn.transaction():
        conn.execute(
            "UPDATE orgs SET gemini_api_key_enc = %s, gemini_model = %s WHERE id = %s",
            (api_key_enc, model, org_id),
        )
        audit(
            conn,
            org_id,
            actor,
            "settings.gemini",
            None,
            {"configured": bool(api_key_enc), "model": model},
        )
