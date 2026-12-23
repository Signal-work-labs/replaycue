import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../api/endpoints";
import { useAuth } from "../context/AuthContext";
import type { PlatformAuditEntry, PlatformInvitation, PlatformOrg } from "../types/api";
import { fmtDay } from "../utils/format";

export function PlatformAdminPage() {
  const { handleAuthError } = useAuth();
  const [orgs, setOrgs] = useState<PlatformOrg[]>([]);
  const [selectedOrg, setSelectedOrg] = useState("");
  const [invitations, setInvitations] = useState<PlatformInvitation[]>([]);
  const [audit, setAudit] = useState<PlatformAuditEntry[]>([]);
  const [newOrgName, setNewOrgName] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"member" | "admin">("member");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [nextOrgs, nextAudit] = await Promise.all([api.platformOrgs(), api.platformAudit()]);
      setOrgs(nextOrgs);
      setAudit(nextAudit);
      setSelectedOrg((current) => current || nextOrgs[0]?.id || "");
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Unable to load platform administration.");
    }
  }, [handleAuthError]);

  const loadInvitations = useCallback(async () => {
    if (!selectedOrg) { setInvitations([]); return; }
    try {
      setInvitations(await api.platformInvitations(selectedOrg));
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Unable to load invitations.");
    }
  }, [handleAuthError, selectedOrg]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { void loadInvitations(); }, [loadInvitations]);

  async function submitOrg(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setError(""); setMessage("");
    try {
      const org = await api.createPlatformOrg(newOrgName.trim());
      setNewOrgName(""); setOrgs((current) => [...current, org].sort((a, b) => a.name.localeCompare(b.name)));
      setSelectedOrg(org.id); setMessage(`Workspace “${org.name}” created.`);
      setAudit(await api.platformAudit());
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not create workspace.");
    } finally { setBusy(false); }
  }

  async function submitInvite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedOrg) return;
    setBusy(true); setError(""); setMessage("");
    try {
      await api.createPlatformInvitation({ org_id: selectedOrg, email: inviteEmail.trim(), role: inviteRole });
      setInviteEmail(""); setMessage("Invitation sent by email.");
      await Promise.all([loadInvitations(), api.platformAudit().then(setAudit)]);
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not send invitation.");
    } finally { setBusy(false); }
  }

  async function revokeInvitation(item: PlatformInvitation) {
    setError(""); setMessage("");
    try {
      await api.revokePlatformInvitation(item.id);
      setMessage(`Invitation for ${item.email} revoked.`);
      await Promise.all([loadInvitations(), api.platformAudit().then(setAudit)]);
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not revoke invitation.");
    }
  }

  const currentOrg = orgs.find((org) => org.id === selectedOrg);

  return (
    <div className="platform-admin-page">
      <header className="page-head overview-head">
        <div><h1>Platform workspace management</h1><p>Create workspaces, manage invitations and review platform activity.</p></div>
      </header>
      {error && <p className="error" role="alert">{error}</p>}
      {message && <p className="success" role="status">{message}</p>}

      <section className="panel platform-section" aria-labelledby="platform-workspaces">
        <div className="section-heading"><div><h2 id="platform-workspaces">Workspaces</h2><p className="help">Create a workspace, then send its first invitation.</p></div></div>
        <form className="platform-form" onSubmit={(event) => void submitOrg(event)}>
          <label htmlFor="platform-org-name">New workspace name</label>
          <input id="platform-org-name" value={newOrgName} maxLength={80} required placeholder="e.g. Acme Sales"
            onChange={(event) => setNewOrgName(event.target.value)} />
          <button className="btn primary" type="submit" disabled={busy || !newOrgName.trim()}>{busy ? "Saving…" : "Create workspace"}</button>
        </form>
        <label htmlFor="platform-org-select">Manage workspace</label>
        <select id="platform-org-select" value={selectedOrg} onChange={(event) => setSelectedOrg(event.target.value)}>
          {!orgs.length && <option value="">No workspaces yet</option>}
          {orgs.map((org) => <option key={org.id} value={org.id}>{org.name}</option>)}
        </select>
      </section>

      <section className="panel platform-section" aria-labelledby="platform-invitations">
        <div className="section-heading"><div><h2 id="platform-invitations">Invite someone</h2><p className="help">The invitation link is emailed once and expires after 7 days.</p></div></div>
        <form className="platform-form invitation-form" onSubmit={(event) => void submitInvite(event)}>
          <label htmlFor="invite-email">Email address</label>
          <input id="invite-email" type="email" autoComplete="email" required value={inviteEmail}
            onChange={(event) => setInviteEmail(event.target.value)} placeholder="person@company.com" />
          <label htmlFor="invite-role">Workspace role</label>
          <select id="invite-role" value={inviteRole} onChange={(event) => setInviteRole(event.target.value as "member" | "admin")}>
            <option value="member">Member</option><option value="admin">Workspace admin</option>
          </select>
          <button className="btn primary" type="submit" disabled={busy || !selectedOrg || !inviteEmail.trim()}>
            {busy ? "Sending…" : `Invite to ${currentOrg?.name ?? "workspace"}`}
          </button>
        </form>
        <h3>Recent invitations{currentOrg ? ` · ${currentOrg.name}` : ""}</h3>
        {invitations.length ? (
          <div className="table-wrapper" role="region" tabIndex={0} aria-label="Recent invitations">
            <table><thead><tr><th>Email</th><th>Role</th><th>Status</th><th>Expires</th><th /></tr></thead>
              <tbody>{invitations.map((item) => {
                const status = item.accepted_at ? "Accepted" : new Date(item.expires_at) <= new Date() ? "Expired" : item.revoked_at ? "Revoked" : "Pending";
                return <tr key={item.id}><td>{item.email}</td><td>{item.role}</td><td>{status}</td><td>{fmtDay(item.expires_at)}</td>
                  <td>{status === "Pending" && <button type="button" className="btn" onClick={() => void revokeInvitation(item)}>Revoke</button>}</td></tr>;
              })}</tbody>
            </table>
          </div>
        ) : <p className="meta">No invitations for this workspace.</p>}
      </section>

      <section className="panel platform-section" aria-labelledby="platform-audit">
        <div className="section-heading"><div><h2 id="platform-audit">Platform activity</h2><p className="help">Workspace creation and invitation events.</p></div></div>
        {audit.length ? <div className="table-wrapper" role="region" tabIndex={0} aria-label="Platform activity"><table>
          <thead><tr><th>When</th><th>Administrator</th><th>Action</th><th>Target</th></tr></thead>
          <tbody>{audit.map((entry, index) => <tr key={`${entry.at}-${index}`}><td>{fmtDay(entry.at)}</td><td>{entry.actor_email}</td>
            <td>{entry.action}</td><td>{entry.target ?? "—"}</td></tr>)}</tbody>
        </table></div> : <p className="meta">No platform activity yet.</p>}
      </section>
    </div>
  );
}
