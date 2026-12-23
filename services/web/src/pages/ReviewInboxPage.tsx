import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/endpoints";
import { CoachingActions } from "../components/CoachingActions";
import { Chip } from "../components/Chip";
import { useAuth } from "../context/AuthContext";
import type { CallReview, ReviewInbox, ReviewUpdate, ReviewView } from "../types/api";
import { fmtDate, formatActor, shortId } from "../utils/format";

const PAGE_SIZE = 25;
const VIEWS = [
  { value: "open", label: "Open", empty: "No calls are waiting for review." },
  { value: "mine", label: "Assigned to me", empty: "You have no open assigned reviews." },
  { value: "reviewed", label: "Reviewed", empty: "No calls have been marked reviewed." },
] as const;

function ReviewCard({ call, assignees, actor, onSaved }: {
  call: CallReview;
  assignees: string[];
  actor: string;
  onSaved: (message: string) => void;
}) {
  const { handleAuthError } = useAuth();
  const [assignee, setAssignee] = useState(call.assignee ?? "");
  const [dueOn, setDueOn] = useState(call.due_on ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const reviewed = Boolean(call.reviewed_at);
  const label = call.external_id || shortId(call.id);
  const assignmentChanged = assignee !== (call.assignee ?? "");
  const dueDateChanged = dueOn !== (call.due_on ?? "");
  const unavailableAssignee = call.assignee && !assignees.includes(call.assignee) ? call.assignee : null;

  async function save(markReviewed?: boolean) {
    const update: ReviewUpdate = {};
    if (assignmentChanged) update.assignee = assignee || null;
    if (dueDateChanged) update.due_on = dueOn || null;
    if (markReviewed !== undefined) update.reviewed = markReviewed;
    setBusy(true);
    setError("");
    try {
      await api.updateReview(call.id, update);
      const action = markReviewed === undefined ? "Review details saved" : markReviewed ? "Marked reviewed" : "Review reopened";
      onSaved(`${action} · ${label}`);
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not save the review.");
    } finally {
      setBusy(false);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submitter = (event.nativeEvent as SubmitEvent).submitter;
    if (submitter?.getAttribute("value") === "review") void save(!reviewed);
    else if (assignmentChanged || dueDateChanged) void save();
  }

  return (
    <article className="panel review-card" aria-label={label}>
      <div>
        <h2><Link to={`/calls/${encodeURIComponent(call.id)}`}>{label}</Link></h2>
        <p className="meta">Added {fmtDate(call.created_at)}</p>
        {reviewed && call.reviewed_at && (
          <p className="meta">
            Reviewed {fmtDate(call.reviewed_at)}{call.reviewed_by ? ` by ${formatActor(call.reviewed_by)}` : ""}
          </p>
        )}
        <div className="review-flags">
          {call.high_count > 0 && <Chip severity="high">{call.high_count} high</Chip>}
          {call.medium_count > 0 && <Chip severity="medium">{call.medium_count} medium</Chip>}
        </div>
      </div>
      <form className="review-edit" onSubmit={handleSubmit}>
        <label>
          Assigned to
          <select value={assignee} onChange={(event) => setAssignee(event.target.value)} disabled={busy}>
            <option value="">Unassigned</option>
            {unavailableAssignee && <option value={unavailableAssignee} disabled>{formatActor(unavailableAssignee)} (unavailable)</option>}
            {assignees.map((item) => <option key={item} value={item}>{item === actor ? "Me" : formatActor(item)}</option>)}
          </select>
        </label>
        <label>
          Follow-up date
          <input type="date" value={dueOn} onChange={(event) => setDueOn(event.target.value)} disabled={busy} />
        </label>
        <div className="review-actions">
          <button type="submit" className="btn" disabled={busy || (!assignmentChanged && !dueDateChanged)}>Save details</button>
          <button type="submit" className="btn primary" value="review" disabled={busy}>{reviewed ? "Reopen review" : "Mark reviewed"}</button>
        </div>
        {error && <p className="error" role="alert">{error}</p>}
      </form>
    </article>
  );
}

export function ReviewInboxPage() {
  const { me, handleAuthError } = useAuth();
  const [view, setView] = useState<ReviewView>("open");
  const [page, setPage] = useState(0);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<ReviewInbox | null>(null);
  const [pending, setPending] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let active = true;
    api.reviews(view, PAGE_SIZE, page * PAGE_SIZE).then((data) => {
      if (!active) return;
      if (page > 0 && data.calls.length === 0) {
        setPage((value) => value - 1);
      } else {
        setResult(data);
        setPending(false);
      }
    }).catch((err) => {
      if (active && !handleAuthError(err)) {
        setError(err instanceof Error ? err.message : "Could not load the review inbox.");
        setPending(false);
      }
    });
    return () => { active = false; };
  }, [view, page, revision, handleAuthError]);

  function reload() {
    setPending(true);
    setError("");
    setRevision((value) => value + 1);
  }

  function goTo(nextView: ReviewView, nextPage: number) {
    if (view === nextView && page === nextPage) return;
    setResult(null);
    setPending(true);
    setError("");
    setNotice("");
    setView(nextView);
    setPage(nextPage);
  }

  return (
    <div className="review-inbox">
      <header className="page-head overview-head">
        <div>
          <h1>Review inbox &amp; coaching queue</h1>
          <p>Review flagged calls, assign ownership, and track evidence-linked coaching actions.</p>
        </div>
        <div className="row-actions"><Link className="btn" to="/">Browse calls</Link><button className="btn primary" type="button" onClick={() => {
          const queue = document.getElementById("review-coaching-queue");
          queue?.scrollIntoView({block:"start"}); queue?.focus();
        }}>Coaching actions</button></div>
      </header>
      <div className="seg-ctl review-filters" role="group" aria-label="Review queue">
        {VIEWS.map(({ value, label }) => (
          <button key={value} type="button" aria-pressed={view === value} onClick={() => goTo(value, 0)}>{label}</button>
        ))}
      </div>
      {notice && <p className="review-notice" role="status">{notice}</p>}
      {error && (
        <section className="panel">
          <p className="error" role="alert">{error}</p>
          <button type="button" className="btn" onClick={reload}>Try again</button>
        </section>
      )}
      {!result && pending && <p className="meta" role="status">Loading reviews…</p>}
      {result && !error && (
        <section className="review-results" aria-label="Calls in this queue" aria-busy={pending}>
          {result.calls.length === 0 && (
            <div className="panel empty">
              <p>{VIEWS.find(({ value }) => value === view)?.empty}</p>
              {view !== "open" && <button type="button" className="btn" onClick={() => goTo("open", 0)}>See open reviews</button>}
            </div>
          )}
          {result.calls.map((call) => (
            <ReviewCard
              key={JSON.stringify([call.id, call.assignee, call.due_on, call.reviewed_at])}
              call={call}
              actor={me?.subject ?? me?.actor ?? ""}
              assignees={result.assignees}
              onSaved={(message) => {
                setNotice(message);
                reload();
              }}
            />
          ))}
          {(page > 0 || result.has_more) && (
            <nav className="review-actions" aria-label="Review pages">
              <button className="btn" type="button" disabled={pending || page === 0} onClick={() => goTo(view, page - 1)}>Previous</button>
              <span className="meta">Page {page + 1}</span>
              <button className="btn" type="button" disabled={pending || !result.has_more} onClick={() => goTo(view, page + 1)}>Next</button>
            </nav>
          )}
        </section>
      )}
      <div id="review-coaching-queue" className="settings-anchor" tabIndex={-1}><CoachingActions /></div>
    </div>
  );
}
