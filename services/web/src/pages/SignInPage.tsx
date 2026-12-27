import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { apiUrl } from "../api/client";
import { api } from "../api/endpoints";
import replayCueMark from "../assets/replaycue-mark.svg?no-inline";
import { useAuth } from "../context/AuthContext";
import type { AuthConfig } from "../types/api";

export function SignInPage() {
  const { me, authError } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const [ssoConfig, setSsoConfig] = useState<AuthConfig | null>(null);
  const [configFailed, setConfigFailed] = useState(false);
  const [urlError, setUrlError] = useState<string | null>(null);

  useEffect(() => {
    const err = searchParams.get("error");
    if (err) {
      setUrlError(err);
      const next = new URLSearchParams(searchParams);
      next.delete("error");
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  useEffect(() => {
    if (me) navigate(me.super_admin ? "/platform" : "/", { replace: true });
  }, [me, navigate]);

  useEffect(() => {
    let active = true;
    void api.authConfig().then(
      (config) => { if (active) setSsoConfig(config); },
      () => { if (active) setConfigFailed(true); },
    );
    return () => { active = false; };
  }, []);

  const reason = urlError || authError;
  const provider = ssoConfig?.google ? "Google" : "your single sign-on provider";

  return (
    <><div className="signin-wrap">
      <section className="panel signin-card" aria-labelledby="signin-title">
        <header className="signin-header">
          <img className="signin-emblem" src={replayCueMark} alt="" width="44" height="44" />
          <h1 id="signin-title">Sign in to ReplayCue</h1>
          <p>Use your invited account to review calls, deals and coaching actions.</p>
        </header>
        {reason && <p className="error signin-message" role="alert">{reason}</p>}
        {ssoConfig?.sso ? (
          <>
            <a className="btn primary signin-continue" href={apiUrl("/auth/login")} aria-describedby="signin-account-guide">
              {ssoConfig.google ? "Continue with Google" : "Continue with SSO"}
            </a>
            <p className="signin-account-help" id="signin-account-guide">
              Joining a workspace? Use the account that received your invitation.
            </p>
            <details className="signin-help">
              <summary>Trouble signing in?</summary>
              <p>Check which email address you selected in {provider}. If you were invited to a workspace, open your invitation first. If you still can’t sign in, contact whoever invited you.</p>
            </details>
          </>
        ) : configFailed ? (
          <p className="error signin-message" role="alert">Couldn’t load sign-in. Refresh the page to try again.</p>
        ) : ssoConfig ? (
          <p className="signin-message" role="status">Sign-in isn’t configured. Contact whoever gave you access.</p>
        ) : (
          <p className="signin-message" role="status">Loading sign-in options…</p>
        )}
      </section>
    </div><footer className="auth-footer">ReplayCue · Workspace authentication</footer></>
  );
}
