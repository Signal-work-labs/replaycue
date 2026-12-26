import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/endpoints";
import { StatusTag } from "../components/StatusTag";
import { useAuth } from "../context/AuthContext";
import type { CallImport, CallStatus, ConnectorImportRejection, ImportHistory, ImportPage } from "../types/api";
import { fmtDate, shortId } from "../utils/format";

const PAGE_SIZE = 25;
const STATUS_OPTIONS: { value: CallStatus | ""; label: string }[] = [
  { value: "", label: "All statuses" },
  { value: "queued", label: "Queued" },
  { value: "processing", label: "Processing" },
  { value: "done", label: "Done" },
  { value: "failed", label: "Failed" },
];

const FAILURES: Record<string, string> = {
  download: "Could not download or read the source recording.",
  source_unavailable: "The provider refused the download or the link expired. If a retry fails, import a fresh recording.",
  transcription: "Could not transcribe the recording. Check that the file plays and contains speech.",
  analysis: "The transcript could not be analyzed. Retry after checking that the analysis service is available.",
};

const REJECTION_DETAILS: Record<ConnectorImportRejection["failure_code"], { title: string; guidance: string }> = {
  invalid_payload: {
    title: "Connector payload could not be read",
    guidance: "Check the provider webhook format and resend the delivery after correcting it.",
  },
  unsafe_recording_url: {
    title: "Recording URL was blocked",
    guidance: "Use a public HTTPS recording link that does not resolve to a private or local network address, then resend it.",
  },
  invalid_transcript: {
    title: "Transcript could not be parsed",
    guidance: "Check the transcript format and that it contains timestamped speaker lines, then resend it.",
  },
};

function failureText(code: string | null): string {
  return (code && FAILURES[code]) || "Processing failed. Open the call for more detail.";
}

function ImportCard({ item, revision, onRetry }: {
  item: CallImport;
  revision: number;
  onRetry: (name: string) => void;
}) {
  const { handleAuthError } = useAuth();
  const [expanded, setExpanded] = useState(false);
  const [history, setHistory] = useState<ImportHistory | null>(null);
  const [historyError, setHistoryError] = useState("");
  const [retryError, setRetryError] = useState("");
  const [retrying, setRetrying] = useState(false);
  const name = item.external_id || shortId(item.id);

  useEffect(() => {
    if (!expanded) return;
    let active = true;
    api.importHistory(item.id)
      .then((result) => {
        if (active) {
          setHistory(result);
          setHistoryError("");
        }
      })
      .catch((err) => {
        if (active && !handleAuthError(err)) {
          setHistoryError(err instanceof Error ? err.message : "Could not load import history.");
        }
      });
    return () => { active = false; };
  }, [expanded, item.id, item.status, revision, handleAuthError]);

  async function retry() {
    setRetrying(true);
    setRetryError("");
    try {
      await api.retryImport(item.id);
      onRetry(name);
    } catch (err) {
      if (!handleAuthError(err)) {
        setRetryError(err instanceof Error ? err.message : "Could not queue the import.");
      }
    } finally {
      setRetrying(false);
    }
  }

  return (
    <article className="panel import-card" aria-label={name}>
      <div className="import-card-header">
        <div>
          <h2><Link to={`/calls/${encodeURIComponent(item.id)}`}>{name}</Link></h2>
          <p className="meta">{item.source.replaceAll("_", " ")} · {fmtDate(item.created_at)}</p>
        </div>
        <div className="import-actions">
          <StatusTag status={item.transcription_status === "partial" ? "partial" : item.status} />
          {item.can_retry && (
            <button type="button" className="btn primary" disabled={retrying} onClick={() => void retry()}>
              {retrying ? "Queuing…" : "Retry import"}
            </button>
          )}
        </div>
      </div>
      {item.status === "failed" && (item.needs_fresh_source ? (
        <div className="zoom-recovery">
          <h3>Zoom needs a fresh source</h3>
          <p>Zoom declined access or the download link is no longer available. Retrying the same link won’t help.</p>
          {item.can_resume_from_zoom && <p>A newer Zoom delivery for this recording can resume this same import automatically.</p>}
          <p>If Zoom doesn’t send a new delivery, check recording access in Zoom or upload a fresh copy as a new call.</p>
          <div className="import-actions">
            <Link to="/?add=1" className="btn primary">Add a fresh copy</Link>
            <Link to="/settings" className="btn">Check connector settings</Link>
          </div>
        </div>
      ) : (
        <p className="error">{failureText(item.failure_code)}{!item.can_retry && " No source was retained for retry."}</p>
      ))}
      {retryError && <p className="error" role="alert">{retryError}</p>}
      <details onToggle={(event) => setExpanded(event.currentTarget.open)}>
        <summary>Import history</summary>
        {historyError ? <p className="error" role="alert">{historyError}</p> : !history ? (
          <p className="meta" role="status">Loading history…</p>
        ) : history.events.length ? (
          <>
            <ol className="import-events">
              {history.events.map((event, index) => (
                <li key={`${event.occurred_at}-${index}`}>
                  <StatusTag status={event.status} />
                  <time className="meta" dateTime={event.occurred_at}>{fmtDate(event.occurred_at)}</time>
                  {event.status === "failed" && <span className="meta">{failureText(event.failure_code)}</span>}
                </li>
              ))}
            </ol>
            {history.has_older && <p className="meta">Showing the latest 100 events.</p>}
          </>
        ) : <p className="meta">No events recorded. This call was imported before history tracking began.</p>}
      </details>
    </article>
  );
}

export function ImportsPage() {
  const { handleAuthError } = useAuth();
  const [params, setParams] = useSearchParams();
  const status = STATUS_OPTIONS.find((option) => option.value === params.get("status"))?.value ?? "";
  const [page, setPage] = useState(0);
  const [revision, setRevision] = useState(0);
  const [data, setData] = useState<ImportPage | null>(null);
  const [rejections, setRejections] = useState<ConnectorImportRejection[] | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    let poll: number | undefined;
    async function load() {
      try {
        const [result, rejected] = await Promise.all([
          api.imports(status, PAGE_SIZE, page * PAGE_SIZE),
          api.rejectedConnectorImports(25),
        ]);
        if (!active) return;
        if (page > 0 && !result.imports.length) {
          setPage((previous) => previous - 1);
          return;
        }
        setData(result);
        setRejections(rejected);
        setError("");
        if (result.imports.some((item) => item.status === "queued" || item.status === "processing")) {
          poll = window.setTimeout(() => void load(), 4000);
        }
      } catch (err) {
        if (active && !handleAuthError(err)) {
          setError(err instanceof Error ? err.message : "Could not load imports.");
        }
      }
    }
    void load();
    return () => {
      active = false;
      window.clearTimeout(poll);
    };
  }, [status, page, revision, handleAuthError]);

  function goTo(nextPage: number) {
    setData(null);
    setError("");
    setPage(nextPage);
  }

  return (
    <div className="imports-page">
      <header className="page-head overview-head">
        <div>
          <h1>Imports &amp; recovery</h1>
          <p>Track calls accepted from uploads and connectors, and retry failed processing.</p>
        </div>
        <Link className="btn primary" to="/?add=1">+ Add a call</Link>
      </header>
      <div className="import-toolbar">
        <select aria-label="Import status" value={status} onChange={(event) => {
          const next = event.target.value;
          goTo(0);
          setNotice("");
          setParams(next ? { status: next } : {});
        }}>
          {STATUS_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
        </select>
        <button type="button" className="btn" onClick={() => setRevision((value) => value + 1)}>Refresh</button>
        <Link to="/settings">Connector settings</Link>
      </div>
      {notice && <p className="review-notice" role="status">{notice}</p>}
      {error ? null : !rejections ? (
        <p className="meta" role="status">Loading connector delivery history…</p>
      ) : (
        <section className="panel connector-rejections" aria-labelledby="connector-rejections-title">
          <div className="connector-rejections-heading">
            <div>
              <h2 id="connector-rejections-title">Deliveries rejected before import</h2>
              <p className="help">These authenticated connector deliveries did not create a call. Fix the source issue and resend the call from its provider.</p>
            </div>
            {rejections.length > 0 && <span className="status st-failed">{rejections.length} recent</span>}
          </div>
          {rejections.length ? (
            <ul className="connector-rejection-list">
              {rejections.map((item) => {
                const detail = REJECTION_DETAILS[item.failure_code];
                return (
                  <li key={item.id}>
                    <div className="connector-rejection-meta">
                      <strong>{detail.title}</strong>
                      <span className="meta">{item.source.replaceAll("_", " ")} · <time dateTime={item.occurred_at}>{fmtDate(item.occurred_at)}</time></span>
                    </div>
                    <p>{detail.guidance}</p>
                  </li>
                );
              })}
            </ul>
          ) : <p className="meta connector-rejection-footnote">No connector deliveries have been rejected in the last 30 days.</p>}
          <p className="meta connector-rejection-footnote">Only the connector, failure category, and time are retained. Delivery content and secrets are not stored here.</p>
        </section>
      )}
      {error ? <p className="error" role="alert">{error}</p> : !data ? (
        <p className="meta" role="status">Loading imports…</p>
      ) : (
        <>
          <section className="import-list" aria-label="Import results">
            {data.imports.length ? [
              { label: "Action Required", items: data.imports.filter((item) => item.status === "failed") },
              { label: "Processing & completed queue", items: data.imports.filter((item) => item.status !== "failed") },
            ].filter((group) => group.items.length > 0).flatMap((group) => [
                <h2 key={group.label} className="import-group-title">{group.label} <span className="count">{group.items.length} on this page</span></h2>,
                ...group.items.map((item) => (
                  <ImportCard key={item.id} item={item} revision={revision} onRetry={(name) => {
                    setNotice(`Retry queued · ${name}`);
                    setRevision((value) => value + 1);
                  }} />
                ))
            ]) : (
              <div className="panel empty">
                <p>{status ? "No imports match this status." : "No calls have been imported."}</p>
                {status ? <Link to="/imports">Show all imports</Link> : <Link to="/?add=1">Import your first call</Link>}
              </div>
            )}
          </section>
          {(page > 0 || data.has_more) && (
            <nav className="import-actions import-pages" aria-label="Import pages">
              <button className="btn" type="button" disabled={page === 0} onClick={() => goTo(page - 1)}>Previous</button>
              <span className="meta">Page {page + 1}</span>
              <button className="btn" type="button" disabled={!data.has_more} onClick={() => goTo(page + 1)}>Next</button>
            </nav>
          )}
        </>
      )}
    </div>
  );
}
