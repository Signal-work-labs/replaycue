import { useEffect, useId, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/endpoints";
import { useAuth } from "../context/AuthContext";
import type { CallDetail, CoachingAction } from "../types/api";
import { fmtTime } from "../utils/format";

export function CoachingActions({ call }: { call?: CallDetail }) {
  const { me, handleAuthError } = useAuth();
  const callId = call?.id;
  const titleId = useId();
  const [data, setData] = useState<{ actions: CoachingAction[]; assignees: string[]; has_more: boolean }>();
  const [filter, setFilter] = useState("open");
  const now = new Date();
  const today = [now.getFullYear(), String(now.getMonth() + 1).padStart(2, "0"), String(now.getDate()).padStart(2, "0")].join("-");
  const queue = callId ? "all" : filter;
  const cutoff = queue === "overdue" ? today : undefined;
  const [revision, reload] = useState(0);
  const [page, setPage] = useState(0);
  const [segment, setSegment] = useState("");
  const [assignee, setAssignee] = useState("");
  const [due, setDue] = useState("");
  const [instruction, setInstruction] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    api.coachingActions(callId, page * 25, queue, cutoff).then((value) => {
      if (active) setData(value);
    }).catch((err) => {
      if (active && !handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not load coaching actions.");
    });
    return () => { active = false; };
  }, [callId, page, revision, queue, cutoff, handleAuthError]);

  const evidence = call?.segments.find((entry) => String(entry.id) === segment);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!callId || !evidence || !assignee || !due || !instruction.trim()) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await api.createCoachingAction(callId, { segment_idx: evidence.id, assignee, due_on: due, instruction: instruction.trim() });
      setSegment(""); setAssignee(""); setDue(""); setInstruction("");
      setPage(0); reload((value) => value + 1); setNotice("Coaching action assigned.");
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not assign the action.");
    } finally { setBusy(false); }
  }

  async function update(id: string, action: "acknowledge" | "complete") {
    setBusy(true); setError(""); setNotice("");
    try {
      const changed = await api.updateCoachingAction(id, action);
      setData((value) => value && { ...value, actions: value.actions.map((entry) => entry.id === id ? changed : entry) });
      if (!callId && action === "complete") { setPage(0); reload((value) => value + 1); }
      setNotice(action === "acknowledge" ? "Action acknowledged." : "Action completed.");
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not update the action.");
    } finally { setBusy(false); }
  }

  return (
    <section id={call ? "call-coaching-actions" : undefined} tabIndex={call ? -1 : undefined} className="panel coaching-actions no-print" aria-labelledby={titleId}>
      <div className="coaching-heading">
        <h2 id={titleId}>Coaching actions</h2>
        <p className="meta">{call ? "Turn one moment from the call into a specific practice task." : me?.admin ? "Track assigned practice separately from call reviews." : "Your private practice tasks, linked to the call moment."}</p>
      </div>
      {!call && <label className="coaching-queue-filter">Show actions
        <select value={filter} disabled={busy} onChange={(event) => {
          setData(undefined); setError(""); setNotice(""); setPage(0); setFilter(event.target.value);
        }}>
          <option value="open">Open</option>
          <option value="overdue">Overdue</option>
          {me?.admin && <option value="ready">Ready to complete</option>}
          <option value="completed">Completed</option>
          <option value="all">All actions</option>
        </select>
      </label>}
      {me?.admin && call && data && <details className="coaching-form">
        <summary>Assign an action</summary>
        {data.assignees.length === 0 ? <p className="meta">Invite a workspace member in Settings before assigning an action.</p> : (
          <form onSubmit={create}>
            <div className="coaching-fields">
              <label>Transcript moment
                <select required disabled={busy} value={segment} onChange={(e) => setSegment(e.target.value)}>
                  <option value="">Choose a timestamp</option>
                  {call.segments.map((line) => <option key={line.id} value={line.id}>{fmtTime(line.start_s)} · {line.speaker} · {line.text.slice(0, 85)}</option>)}
                </select>
              </label>
              <label>Assign to
                <select required disabled={busy} value={assignee} onChange={(e) => setAssignee(e.target.value)}>
                  <option value="">Choose a teammate</option>
                  {data.assignees.map((email) => <option key={email}>{email}</option>)}
                </select>
              </label>
              <label>Due date<input type="date" required disabled={busy} value={due} onChange={(e) => setDue(e.target.value)} /></label>
              <label className="coaching-instruction">What should they practice?
                <textarea required disabled={busy} rows={3} maxLength={1000} value={instruction} onChange={(e) => setInstruction(e.target.value)} placeholder="e.g. Confirm who owns the next step and when it will happen." />
              </label>
            </div>
            {evidence && <p className="meta"><strong>Evidence:</strong> “{evidence.text}”</p>}
            <button type="submit" className="btn primary" disabled={busy || !evidence || !assignee || !due || !instruction.trim()}>Assign coaching action</button>
          </form>
        )}
      </details>}
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="msg" role="status">{notice}</p>}
      {!data && !error && <p className="meta" role="status">Loading coaching actions…</p>}
      {data?.actions.length === 0 && <p className="meta">No coaching actions {call ? "for this call" : "match this filter"}.</p>}
      {data && data.actions.length > 0 && <ul className="coaching-items">
        {data.actions.map((item) => (
          <li key={item.id}>
            <div className="coaching-item-head"><strong>{item.instruction}</strong>
              <span className="coaching-state">{item.status === "assigned" ? "Assigned" : item.status === "acknowledged" ? "Acknowledged" : "Completed"}</span>
            </div>
            <p className="meta">{item.assignee} · {item.status !== "completed" && item.due_on < today ? "Overdue since" : item.status !== "completed" && item.due_on === today ? "Due today:" : "Due"} <time dateTime={item.due_on}>{item.due_on}</time></p>
            {!item.evidence_available || (call && call.segments.find((line) => line.id === item.segment_idx)?.text !== item.evidence_text)
              ? <p className="meta">{fmtTime(item.evidence_start_s)} · {item.evidence_speaker} (original transcript)</p>
              : <Link to={`/calls/${encodeURIComponent(item.call_id)}?line=${item.segment_idx}`}>{item.call_name || "Open call"} · {fmtTime(item.evidence_start_s)} · {item.evidence_speaker}</Link>}
            <blockquote>“{item.evidence_text}”</blockquote>
            {item.can_acknowledge && <button className="btn" type="button" disabled={busy} onClick={() => void update(item.id, "acknowledge")}>Acknowledge</button>}
            {item.can_complete && <button className="btn primary" type="button" disabled={busy} onClick={() => void update(item.id, "complete")}>Mark complete</button>}
          </li>
        ))}
      </ul>}
      {data && (page > 0 || data.has_more) && <div className="row-actions">
        <button type="button" className="btn" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous actions</button>
        <button type="button" className="btn" disabled={!data.has_more} onClick={() => setPage(page + 1)}>Next actions</button>
      </div>}
    </section>
  );
}
