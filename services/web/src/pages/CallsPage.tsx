import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { downloadCallsCsv } from "../api/client";
import { api } from "../api/endpoints";
import { AddCallPanel } from "../components/AddCallPanel";
import { FirstCallGuide } from "../components/FirstCallGuide";
import { Chip } from "../components/Chip";
import { SearchIcon } from "../components/Icons";
import { SavedCallViews, type CallFilters } from "../components/SavedCallViews";
import { StatusTag } from "../components/StatusTag";
import { useAuth } from "../context/AuthContext";
import type { CallStatus, CallSummary, SearchHit } from "../types/api";
import { fmtDate, fmtTime, shortId } from "../utils/format";

const recentSearches = new Map<string, Pick<CallFilters, "query" | "meaning">>();
const defaultSearch = { query: "", meaning: false };

export function CallsPage() {
  const { me, handleAuthError } = useAuth();
  const navigate = useNavigate();

  const accountKey = JSON.stringify([me?.org_id, me?.actor]);
  const previous = recentSearches.get(accountKey) ?? defaultSearch;
  const [query, setQuery] = useState(previous.query);
  const [debouncedQuery, setDebouncedQuery] = useState(previous.query);
  const [meaningMode, setMeaningMode] = useState(Boolean(me?.semantic_search) && previous.meaning);
  const [statusFilter, setStatusFilter] = useState<CallStatus | "">("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [repFilter, setRepFilter] = useState("");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [severityFilter, setSeverityFilter] = useState<CallFilters["severity"]>("");
  const [trackerFilter, setTrackerFilter] = useState("");
  const [trackers, setTrackers] = useState<string[]>([]);
  const [searchParams, setSearchParams] = useSearchParams();
  const [initialMode, setInitialMode] = useState<"upload" | "paste">("upload");
  const showAdd = searchParams.get("add") === "1";
  const addPanelRef = useRef<HTMLDivElement>(null);
  const focusAdd = useRef(false);
  const openAdd = (mode: "upload" | "paste") => {
    setInitialMode(mode);
    focusAdd.current = true;
    const next = new URLSearchParams(searchParams);
    next.set("add", "1");
    setSearchParams(next, { replace: true });
    if (showAdd && mode === initialMode) addPanelRef.current?.focus();
  };
  useEffect(() => {
    if (showAdd && focusAdd.current) {
      addPanelRef.current?.focus();
      focusAdd.current = false;
    }
  }, [showAdd, initialMode]);

  const toggleAdd = () => {
    const next = new URLSearchParams(searchParams);
    if (showAdd) {
      next.delete("add");
    } else {
      next.set("add", "1");
    }
    setSearchParams(next, { replace: true });
  };
  const [exportBusy, setExportBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const [calls, setCalls] = useState<CallSummary[] | null>(null);
  const [callsError, setCallsError] = useState<string | null>(null);

  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const [pendingIndexCount, setPendingIndexCount] = useState(0);
  const [searchError, setSearchError] = useState<string | null>(null);

  const pollRef = useRef<number | null>(null);
  const requestVersion = useRef(0);

  const effectiveMeaning = Boolean(me?.semantic_search) && meaningMode;
  const hasFilters = Boolean(debouncedQuery.trim() || statusFilter || sourceFilter.trim() || repFilter.trim() ||
    fromDate || toDate || severityFilter || trackerFilter);

  useEffect(() => {
    let active = true;
    api.getSettings().then((settings) => {
      if (active) setTrackers(settings.trackers.map((item) => item.name));
    }).catch((err) => {
      if (!handleAuthError(err)) setTrackers([]);
    });
    return () => { active = false; };
  }, [handleAuthError]);

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedQuery(query), 300);
    return () => window.clearTimeout(t);
  }, [query]);

  useEffect(() => {
    recentSearches.set(accountKey, { query, meaning: meaningMode });
  }, [accountKey, query, meaningMode]);

  const loadCalls = useCallback(async () => {
    if (pollRef.current !== null) {
      window.clearTimeout(pollRef.current);
      pollRef.current = null;
    }
    const version = ++requestVersion.current;
    try {
      const list = await api.listCalls({
        q: debouncedQuery, status: statusFilter, limit: 200,
        source: sourceFilter, rep: repFilter, fromDate, toDate, severity: severityFilter || undefined, tracker: trackerFilter,
      });
      if (version !== requestVersion.current) return;
      setCalls(list);
      setCallsError(null);
      if (list.some((c) => c.status === "queued" || c.status === "processing")) {
        pollRef.current = window.setTimeout(() => {
          void loadCalls();
        }, 4000);
      }
    } catch (err) {
      if (version === requestVersion.current && !handleAuthError(err)) {
        setCallsError(err instanceof Error ? err.message : "Failed to load calls");
      }
    }
  }, [debouncedQuery, statusFilter, sourceFilter, repFilter, fromDate, toDate, severityFilter, trackerFilter, hasFilters, handleAuthError]);

  const loadLines = useCallback(async () => {
    if (pollRef.current !== null) {
      window.clearTimeout(pollRef.current);
      pollRef.current = null;
    }
    const version = ++requestVersion.current;
    const q = debouncedQuery.trim();
    if (!q) {
      setHits([]);
      setPendingIndexCount(0);
      setSearchError(null);
      return;
    }
    try {
      const res = await api.searchMeaning(q, 30);
      if (version !== requestVersion.current) return;
      setHits(res.results);
      setPendingIndexCount(res.calls_pending);
      setSearchError(null);
    } catch (err) {
      if (version === requestVersion.current && !handleAuthError(err)) {
        setSearchError(err instanceof Error ? err.message : "Search failed");
      }
    }
  }, [debouncedQuery, handleAuthError]);

  useEffect(() => {
    if (effectiveMeaning) {
      void loadLines();
    } else {
      void loadCalls();
    }
    return () => {
      requestVersion.current++;
      if (pollRef.current !== null) {
        window.clearTimeout(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [effectiveMeaning, loadCalls, loadLines]);

  const handleExportCsv = async () => {
    setExportBusy(true);
    setActionError(null);
    try {
      const params = new URLSearchParams();
      if (query.trim()) params.set("q", query.trim());
      if (statusFilter) params.set("status", statusFilter);
      if (sourceFilter.trim()) params.set("source", sourceFilter.trim());
      if (repFilter.trim()) params.set("rep", repFilter.trim());
      if (fromDate) params.set("from_date", fromDate);
      if (toDate) params.set("to_date", toDate);
      if (severityFilter) params.set("severity", severityFilter);
      if (trackerFilter) params.set("tracker", trackerFilter);
      const blob = await downloadCallsCsv(params);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `replaycue-calls-${new Date().toISOString().slice(0, 10)}.csv`;
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      if (!handleAuthError(err)) {
        setActionError(err instanceof Error ? err.message : "Export failed");
      }
    } finally {
      setExportBusy(false);
    }
  };

  const firstReview = calls?.length === 0 && !callsError && !hasFilters && !query.trim() && !effectiveMeaning;
  let countLabel = "";
  if (effectiveMeaning) {
    if (debouncedQuery.trim() && hits) {
      const pending = pendingIndexCount
        ? ` · ${pendingIndexCount} ${pendingIndexCount === 1 ? "call" : "calls"} still being indexed`
        : "";
      countLabel = `closest ${hits.length} lines${pending}`;
    }
  } else if (calls) {
    const filtered = hasFilters;
    countLabel = filtered ? `${calls.length} matching` : `${calls.length} total`;
  }

  return (
    <>
      <div className="page-head">
        <div className="page-title"><h1>Call library</h1><p>Search recordings and transcripts, filter by review status, or add a call.</p></div>
        {countLabel && <span className="count">{countLabel}</span>}
        <span className="spacer" />
        {!effectiveMeaning && me?.admin && (
          <button
            className="btn"
            type="button"
            disabled={exportBusy}
            title="Calls and insights matching the current search, as CSV"
            onClick={handleExportCsv}
          >
            Export CSV
          </button>
        )}
        <button
          className="btn primary"
          type="button"
          aria-expanded={showAdd}
          onClick={toggleAdd}
        >
          {showAdd ? "Close" : "+ Add a call"}
        </button>
      </div>

      {actionError && <p className="error">{actionError}</p>}

      {firstReview && !showAdd && <FirstCallGuide onChoose={openAdd} />}
      {showAdd && (
        <div ref={addPanelRef} tabIndex={-1} aria-label="Add call form">
          <AddCallPanel key={initialMode} initialMode={initialMode} firstReview={firstReview} onAdded={() => {
            if (!effectiveMeaning) void loadCalls();
          }} />
        </div>
      )}

      <section className="panel">
        <div className="toolbar">
          <div className="search-box">
            <SearchIcon />
            <input
              type="search"
              aria-label="Search calls"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={
                effectiveMeaning
                  ? "Describe what was said, e.g. “they need their boss to sign off”"
                  : "Search call names and what was said…"
              }
            />
          </div>
          {me?.semantic_search && (
            <div className="seg-ctl" role="group" aria-label="Search by">
              <button
                type="button"
                aria-pressed={!meaningMode}
                title="Match call names and exact words"
                onClick={() => setMeaningMode(false)}
              >
                Words
              </button>
              <button
                type="button"
                aria-pressed={meaningMode}
                title="Find lines that say the same thing in other words"
                onClick={() => setMeaningMode(true)}
              >
                Meaning
              </button>
            </div>
          )}
          {!effectiveMeaning && (
            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as CallStatus | "")}
            >
              <option value="">All statuses</option>
              <option value="done">done</option>
              <option value="queued">queued</option>
              <option value="processing">processing</option>
              <option value="failed">failed</option>
            </select>
          )}
          {!effectiveMeaning && (
            <details className="call-filter-panel">
              <summary>More filters</summary>
              <div className="call-filter-grid">
                <label>Source<input type="text" maxLength={40} value={sourceFilter} placeholder="e.g. zoom" onChange={(e) => setSourceFilter(e.target.value)} /></label>
                <label>Rep<input type="text" maxLength={200} value={repFilter} placeholder="Rep name" onChange={(e) => setRepFilter(e.target.value)} /></label>
                <label>From<input type="date" value={fromDate} onChange={(e) => setFromDate(e.target.value)} /></label>
                <label>To<input type="date" value={toDate} onChange={(e) => setToDate(e.target.value)} /></label>
                <label>Severity<select value={severityFilter} onChange={(e) => setSeverityFilter(e.target.value as CallFilters["severity"])}>
                  <option value="">Any severity</option><option value="high">High</option><option value="medium">Medium</option>
                  <option value="low">Low</option><option value="info">Info</option>
                </select></label>
                <label>Tracker<select value={trackerFilter} onChange={(e) => setTrackerFilter(e.target.value)}>
                  <option value="">Any tracker</option>{trackers.map((item) => <option key={item} value={item}>{item}</option>)}
                </select></label>
              </div>
            </details>
          )}
        </div>

        {me && (
          <SavedCallViews
            key={accountKey}
            storageKey={`callsight.callViews.${accountKey}`}
            filters={{ query, status: effectiveMeaning ? "" : statusFilter, meaning: effectiveMeaning,
              source: effectiveMeaning ? "" : sourceFilter, rep: effectiveMeaning ? "" : repFilter,
              fromDate: effectiveMeaning ? "" : fromDate, toDate: effectiveMeaning ? "" : toDate,
              severity: effectiveMeaning ? "" : severityFilter, tracker: effectiveMeaning ? "" : trackerFilter }}
            canSearchMeaning={me.semantic_search}
            canManageShared={me.admin}
            onAuthError={handleAuthError}
            onApply={(filters) => {
              setQuery(filters.query);
              setDebouncedQuery(filters.query);
              setStatusFilter(filters.status);
              setMeaningMode(filters.meaning);
              setSourceFilter(filters.source);
              setRepFilter(filters.rep);
              setFromDate(filters.fromDate);
              setToDate(filters.toDate);
              setSeverityFilter(filters.severity);
              setTrackerFilter(filters.tracker);
            }}
          />
        )}

        <div className="table-wrapper" role="region" tabIndex={0} aria-label="Calls table">
          {effectiveMeaning ? (
            <table>
              <thead>
                <tr>
                  <th>Call</th>
                  <th>What was said</th>
                </tr>
              </thead>
              <tbody>
                {searchError ? (
                  <tr>
                    <td colSpan={2} className="error">
                      {searchError}
                    </td>
                  </tr>
                ) : !debouncedQuery.trim() ? (
                  <tr>
                    <td colSpan={2} className="empty">
                      Type what you're looking for. Lines that mean the same thing match, even in different words.
                    </td>
                  </tr>
                ) : !hits ? (
                  <tr>
                    <td colSpan={2} className="empty">
                      Searching…
                    </td>
                  </tr>
                ) : !hits.length ? (
                  <tr>
                    <td colSpan={2} className="empty">
                      {pendingIndexCount
                        ? "Calls are still being indexed for search. Try again in a minute."
                        : "No calls to search yet."}
                    </td>
                  </tr>
                ) : (
                  hits.map((h) => {
                    const target = `/calls/${encodeURIComponent(h.call_id)}?line=${h.idx}`;
                    return (
                      <tr
                        key={`${h.call_id}-${h.idx}`}
                        className="clickable"
                        onClick={(e) => {
                          if (!(e.target as HTMLElement).closest("a")) navigate(target);
                        }}
                      >
                        <td>
                          <Link className="callname" to={target}>
                            {h.call_name || shortId(h.call_id)}
                          </Link>
                          <span className="sub mono">{fmtTime(h.start_s)}</span>
                        </td>
                        <td>
                          <strong>{`${h.speaker}: `}</strong>
                          {h.text}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Call</th>
                  <th>Status</th>
                  <th className="hide-sm">Length</th>
                  <th>Insights</th>
                  <th className="hide-sm">Score</th>
                  <th className="hide-sm">Added</th>
                </tr>
              </thead>
              <tbody>
                {callsError ? (
                  <tr>
                    <td colSpan={6} className="error">
                      {callsError}
                    </td>
                  </tr>
                ) : !calls ? (
                  <tr>
                    <td colSpan={6} className="empty">
                      Loading…
                    </td>
                  </tr>
                ) : !calls.length ? (
                  <tr>
                    <td colSpan={6} className="empty">
                      {hasFilters
                        ? "No calls match."
                        : "No calls yet. Your reviewed calls will appear here."}
                    </td>
                  </tr>
                ) : (
                  calls.map((c) => {
                    const target = `/calls/${encodeURIComponent(c.id)}`;
                    return (
                      <tr
                        key={c.id}
                        className="clickable"
                        onClick={(e) => {
                          if (!(e.target as HTMLElement).closest("a")) navigate(target);
                        }}
                      >
                        <td>
                          <Link className="callname" to={target}>
                            {c.external_id || shortId(c.id)}
                          </Link>
                          <span className="sub">{c.source}</span>
                        </td>
                        <td>
                          <StatusTag status={c.transcription_status === "partial" ? "partial" : c.status} />
                        </td>
                        <td className="hide-sm mono">{c.duration_s == null ? "–" : fmtTime(c.duration_s)}</td>
                        <td>
                          {c.status !== "done" ? (
                            <span className="meta">–</span>
                          ) : (
                            <span>
                              {c.high_count > 0 && <Chip severity="high">{`${c.high_count} high`}</Chip>}
                              {c.medium_count > 0 && <Chip severity="medium">{`${c.medium_count} med`}</Chip>}
                              <span className="meta">
                                {c.high_count || c.medium_count ? `${c.insight_count} total` : `${c.insight_count} notes`}
                              </span>
                            </span>
                          )}
                        </td>
                        <td className="hide-sm mono">{c.score == null ? "–" : String(c.score)}</td>
                        <td className="hide-sm meta">{fmtDate(c.created_at)}</td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </>
  );
}
