import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/endpoints";
import { AccessCard } from "../components/settings/AccessCard";
import { CompetitorsCard } from "../components/settings/CompetitorsCard";
import { ConnectorsCard } from "../components/settings/ConnectorsCard";
import { GeminiCard } from "../components/settings/GeminiCard";
import { PlaybookCard } from "../components/settings/PlaybookCard";
import { ReanalyzeAllCard } from "../components/settings/ReanalyzeAllCard";
import { ScorecardCard } from "../components/settings/ScorecardCard";
import { TrackersCard } from "../components/settings/TrackersCard";
import { useAuth } from "../context/AuthContext";
import type { OrgSettings } from "../types/api";

export function SettingsPage() {
  const { me, handleAuthError } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const [settings, setSettings] = useState<OrgSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [meetResult, setMeetResult] = useState<string | null>(null);

  useEffect(() => {
    const meetParam = searchParams.get("meet");
    if (meetParam) {
      setMeetResult(meetParam);
      const next = new URLSearchParams(searchParams);
      next.delete("meet");
      setSearchParams(next, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  useEffect(() => {
    let active = true;
    api
      .getSettings()
      .then((s) => {
        if (active) {
          setSettings(s);
          setError(null);
        }
      })
      .catch((err) => {
        if (active && !handleAuthError(err)) {
          setError(err instanceof Error ? err.message : "Failed to load settings");
        }
      });
    return () => {
      active = false;
    };
  }, [handleAuthError]);

  if (error) return <p className="error">{error}</p>;
  if (!settings) return <p className="meta">Loading…</p>;

  return (
    <>
      <div className="page-head"><div className="page-title">
        <h1>Workspace settings</h1><p>Manage access, connectors, analysis and coaching configuration.</p>
      </div></div>
      <nav className="settings-index" aria-label="Settings sections">
        {[["settings-access", "Team & permissions"], ["settings-connectors", "Connectors"], ["settings-analysis", "Analysis & coaching"], ...(me?.admin ? [["settings-maintenance", "Maintenance"]] : [])].map(([id, label]) =>
          <button key={id} className="btn" type="button" onClick={() => {
            const target = document.getElementById(id); target?.scrollIntoView({block:"start"}); target?.focus();
          }}>{label}</button>
        )}
      </nav>
      <div className="settings-sections">
        <section id="settings-access" className="settings-anchor" tabIndex={-1} aria-labelledby="settings-access-title">
          <h2 id="settings-access-title">Team &amp; permissions</h2><AccessCard />
        </section>
        <section id="settings-connectors" className="settings-anchor" tabIndex={-1} aria-labelledby="settings-connectors-title">
          <h2 id="settings-connectors-title">Connector configuration</h2><ConnectorsCard meetResult={meetResult} />
        </section>
        <section id="settings-analysis" className="settings-anchor" tabIndex={-1} aria-labelledby="settings-analysis-title">
          <h2 id="settings-analysis-title">Analysis &amp; coaching</h2>
          <div className="settings-grid">
            <CompetitorsCard initialCompetitors={settings.competitors} /><TrackersCard initialTrackers={settings.trackers} />
            <GeminiCard /><ScorecardCard /><PlaybookCard />
          </div>
        </section>
        {me?.admin && <section id="settings-maintenance" className="settings-anchor" tabIndex={-1} aria-labelledby="settings-maintenance-title">
          <h2 id="settings-maintenance-title">Maintenance</h2><ReanalyzeAllCard />
        </section>}
      </div>
    </>
  );
}
