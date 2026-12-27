import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { apiUrl } from "../api/client";
import { api } from "../api/endpoints";

export function EmailLinkPage() {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [error, setError] = useState("");
  const token = searchParams.get("token") ?? "";

  async function acceptInvite() {
    if (!token || busy) return;
    setBusy(true);
    setError("");
    try {
      await api.acceptInvitation(token);
      setAccepted(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "This invitation could not be accepted. Ask an administrator to resend it.");
      setBusy(false);
    }
  }

  return (
    <><div className="signin-wrap">
      <section className="panel signin-card invitation-card" aria-labelledby="invitation-title">
        <header className="signin-header"><h1 id="invitation-title">
          {accepted ? "Invitation accepted" : "Accept your ReplayCue invitation"}
        </h1>
        <p>
          {accepted
            ? "Your workspace is ready. Sign in with Google using the email address this invitation was sent to."
            : "Accept this invitation, then sign in with Google using the invited email address."}
        </p></header>
        {!accepted && <ol className="invitation-steps"><li><strong>1.</strong> Accept the invitation link</li><li><strong>2.</strong> Sign in using the invited email</li></ol>}
        {error && <p className="error" role="alert">{error}</p>}
        {!token && <p className="error" role="alert">This invitation link is missing its token. Ask an administrator to resend it.</p>}
        <div className="invitation-actions">
        {accepted ? (
          <a className="btn primary" href={apiUrl("/auth/login")}>
            Continue with Google
          </a>
        ) : (
          <button className="btn primary" type="button"
            onClick={() => void acceptInvite()} disabled={!token || busy}>
            {busy ? "Checking invitation…" : "Accept invitation"}
          </button>
        )}
        <button className="btn" type="button"
          onClick={() => navigate("/signin", { replace: true })}>
          Back to sign in
        </button>
        </div>
      </section>
    </div><footer className="auth-footer">ReplayCue · Workspace invitations</footer></>
  );
}
