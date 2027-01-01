import { useMemo, useState } from "react";
import type { ReviewCue, ReviewCueKind, ReviewCues, SegmentItem } from "../types/api";
import { fmtTime } from "../utils/format";

const labels: Record<ReviewCueKind, string> = { decision: "Decision wording", follow_up: "Follow-up wording" };
const kinds = ["decision", "follow_up"] as const;

export function preciseTimestamp(seconds: number): string {
  const ms = Math.round(seconds * 1000);
  return `${fmtTime(Math.floor(ms / 1000))}.${String(ms % 1000).padStart(3, "0")}`;
}

function sourceExcerpt(text: string, phrase: string) {
  const match = text.indexOf(phrase);
  const start = Math.max(0, match - 110);
  const end = Math.min(text.length, match + phrase.length + 180);
  return <>{start > 0 && "…"}{text.slice(start, match)}<mark>{phrase}</mark>{text.slice(match + phrase.length, end)}{end < text.length && "…"}</>;
}

export function ReviewOutcomes({ result, segments, hasRecording, partial, unverified, onReview, onTranscript }: {
  result?: ReviewCues | null;
  segments: SegmentItem[];
  hasRecording: boolean;
  partial: boolean;
  unverified: boolean;
  onReview: (segment: SegmentItem) => void;
  onTranscript: () => void;
}) {
  const [filter, setFilter] = useState<ReviewCueKind | "all">("all");
  const [search, setSearch] = useState("");
  const resolved = useMemo(() => {
    const byId = new Map(segments.map(seg => [seg.id, seg]));
    const rows: { cue: ReviewCue; segment: SegmentItem }[] = [];
    let mismatched = 0;
    for (const cue of result?.cues ?? []) {
      const segment = byId.get(cue.segment_id);
      if (!segment || segment.start_s !== cue.start_s || !Number.isFinite(cue.start_s) || cue.start_s < 0 || !cue.phrase || !segment.text.includes(cue.phrase)) {
        mismatched++;
        continue;
      }
      rows.push({ cue, segment });
    }
    return { rows, mismatched };
  }, [result, segments]);
  const q = search.trim().toLocaleLowerCase();
  const visible = resolved.rows.filter(({ cue, segment }) =>
    (filter === "all" || cue.kind === filter) && (!q || segment.text.toLocaleLowerCase().includes(q)));
  const total = result ? result.counts.decision + result.counts.follow_up : 0;
  const capped = result && kinds.some(kind => result.counts[kind] > result.limit_per_kind);

  return <section className="review-outcomes" aria-label="Decisions and follow-ups">
    <div className="outcomes-heading">
      <h3>Decisions &amp; follow-ups</h3>
      <p>English phrase matches, not confirmed outcomes or assigned tasks. {hasRecording ? "Listen to a source line" : "Read a source line"}, then record verified notes using workspace comments.</p>
      {(partial || unverified || !hasRecording) && <div className="outcomes-warning" role="note">
        {partial && <div>Partial transcript: unclear audio is excluded. Outcomes may be missing.</div>}
        {unverified && <div>Speaker identities are unverified. No participant, owner, or assignee is inferred.</div>}
        {!hasRecording && <div>No recording available. Only the supplied transcript can be reviewed.</div>}
      </div>}
    </div>
    {result == null ? <div className="outcomes-empty"><p>Review cues are unavailable for this response. You can still review the transcript directly.</p><button type="button" className="btn" onClick={onTranscript}>Open transcript</button></div> : <>
      {total > 0 && <>
        <div className="outcomes-toolbar no-print">
          <div className="seg-ctl" role="group" aria-label="Filter review wording">
            <button type="button" aria-pressed={filter === "all"} onClick={() => setFilter("all")}>All {total}</button>
            {kinds.map(kind => <button key={kind} type="button" aria-pressed={filter === kind} onClick={() => setFilter(kind)}>{kind === "decision" ? "Decisions" : "Follow-ups"} {result.counts[kind]}</button>)}
          </div>
          <input type="search" aria-label="Search review passages" placeholder="Search review passages" value={search} onChange={event => setSearch(event.target.value)} />
        </div>
        <p className="meta" role="status">{visible.length} shown · {total} matching {total === 1 ? "cue" : "cues"}</p>
        {capped && <p className="meta">Showing up to {result.limit_per_kind} passages per category. Search the full transcript for other wording.</p>}
      </>}
      {resolved.mismatched > 0 && <p className="outcomes-warning" role="alert">Some review cues no longer match this transcript. They are not linked; open the transcript instead.</p>}
      {visible.length === 0 && <div className="outcomes-empty">
        <p>{total === 0 ? "No explicit English decision or follow-up phrases were detected. That does not mean no outcomes occurred." : "No available review passages match this filter."}</p>
        {total > 0 && <button type="button" className="btn" onClick={() => { setFilter("all"); setSearch(""); }}>Clear filters</button>}
        <button type="button" className="btn" onClick={onTranscript}>Open transcript</button>
      </div>}
      {kinds.map(kind => {
        const rows = visible.filter(row => row.cue.kind === kind);
        return rows.length ? <section className="outcome-group" key={kind} aria-label={labels[kind]}>
          <h4>{labels[kind]} <span className="meta">{rows.length}</span></h4>
          <ul className="outcome-list">
            {rows.map(({ cue, segment }) => <li className="outcome-row" key={`${kind}-${segment.id}`}>
              <div className="outcome-source-meta"><span className="mono">{preciseTimestamp(segment.start_s)}</span><span>{unverified ? "Unverified speaker" : segment.speaker}</span></div>
              <blockquote>{sourceExcerpt(segment.text, cue.phrase)}</blockquote>
              <button type="button" className="btn outcome-open no-print" onClick={() => onReview(segment)} aria-label={`${hasRecording ? "Listen and review" : "Review transcript line"} at ${preciseTimestamp(segment.start_s)}`}>
                {hasRecording ? "Listen & review" : "Review transcript line"}
              </button>
            </li>)}
          </ul>
        </section> : null;
      })}
    </>}
  </section>;
}
