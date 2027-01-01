import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type MouseEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { apiUrl } from "../api/client";
import { api } from "../api/endpoints";
import { CoachingActions } from "../components/CoachingActions";
import { ReviewOutcomes } from "../components/ReviewOutcomes";
import { Chip } from "../components/Chip";
import { ConfirmDialog, type ConfirmState } from "../components/ConfirmDialog";
import {
  BackIcon,
  ExpandIcon,
  PauseIcon,
  PlayIcon,
  SearchIcon,
  SkipBackIcon,
  SkipForwardIcon,
  SparklesIcon,
} from "../components/Icons";
import { StatusTag } from "../components/StatusTag";
import { useAuth } from "../context/AuthContext";
import type { CallDetail, DealSummary, InsightItem, PlaybookReview, Severity } from "../types/api";
import { formatActor, fmtDate, fmtTime, money, shortId } from "../utils/format";
import "../styles/call-detail.css";

const GROUPS: Array<[string, Severity[]]> = [
  ["Needs attention", ["high"]],
  ["Watch", ["medium"]],
  ["Notes", ["low", "info"]],
];

const SPEEDS = [1, 1.25, 1.5, 2];

function PlaybookReviewControl({ callId, version, criterionKey, label, review, admin }: {
  callId: string;
  version: number;
  criterionKey: string;
  label: string;
  review?: PlaybookReview;
  admin: boolean;
}) {
  const { handleAuthError } = useAuth();
  const [rating, setRating] = useState<PlaybookReview["rating"] | "">(review?.rating ?? "");
  const [note, setNote] = useState(review?.note ?? "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setRating(review?.rating ?? "");
    setNote(review?.note ?? "");
  }, [review]);

  async function save() {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await api.updatePlaybookReview(callId, criterionKey, { version, rating: rating || null, note });
      setMessage(result ? `Reviewed by ${result.reviewed_by}.` : "AI rating restored.");
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not save the review.");
    } finally {
      setBusy(false);
    }
  }

  if (!admin) return review ? <p className="meta">Manager rating: {review.rating.replaceAll("_", " ")} · {review.reviewed_by} · {fmtDate(review.updated_at)}{review.note ? ` · ${review.note}` : ""}</p> : null;

  return (
    <div className="playbook-manager-review">
      <label>
        Manager rating for {label}
        <select value={rating} disabled={busy} onChange={(event) => {
          const next = event.target.value as typeof rating;
          setRating(next);
          if (!next) setNote("");
        }}>
          <option value="">Use AI rating</option>
          <option value="met">Met</option>
          <option value="partially_met">Partially met</option>
          <option value="not_met">Not met</option>
          <option value="not_applicable">Not applicable</option>
        </select>
      </label>
      <label>
        Manager feedback {!rating && "(select a manager rating to add feedback)"}
        <textarea value={note} maxLength={1000} rows={2} disabled={busy || !rating} onChange={(event) => setNote(event.target.value)} placeholder="Add context for the rep (optional)" />
      </label>
      {review && <p className="meta">Saved by {review.reviewed_by} · {fmtDate(review.updated_at)}</p>}
      <div className="row-actions">
        <button className="btn" type="button" disabled={busy} onClick={() => void save()}>{busy ? "Saving…" : "Save manager review"}</button>
        {message && <span className="meta" role="status">{message}</span>}
        {error && <span className="error" role="alert">{error}</span>}
      </div>
    </div>
  );
}

function initials(name: string): string {
  const parts = name.trim().split(/[\s_-]+/).filter(Boolean);
  if (!parts.length) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
}

export function CallDetailPage() {
  const { id } = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { me, handleAuthError } = useAuth();

  const [call, setCall] = useState<CallDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deals, setDeals] = useState<DealSummary[]>([]);

  const [actionError, setActionError] = useState("");
  const [rerunBusy, setRerunBusy] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null);

  // Stitch workspace view toggles & search
  const [stageTab, setStageTab] = useState<"transcript" | "summary" | "outcomes">("transcript");
  const [rightTab, setRightTab] = useState<"highlights" | "comments">("highlights");
  const [expanded, setExpanded] = useState(false);
  const [transcriptQuery, setTranscriptQuery] = useState("");
  const [showManageSpeakers, setShowManageSpeakers] = useState(false);
  const [showFollowUp, setShowFollowUp] = useState(false);

  // Audio player UI state
  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [mediaDuration, setMediaDuration] = useState<number | null>(null);
  const [speedIdx, setSpeedIdx] = useState(0);
  const [mediaError, setMediaError] = useState("");

  // Selection & comments
  const [sel, setSel] = useState<{ from: number; to: number } | null>(null);
  const [hitSegId, setHitSegId] = useState<number | null>(null);
  const [pendingEvidenceJump, setPendingEvidenceJump] = useState<number | null>(null);
  const [noteBody, setNoteBody] = useState("");
  const [railNoteBody, setRailNoteBody] = useState("");
  const [commentBusy, setCommentBusy] = useState(false);
  const [selMsg, setSelMsg] = useState<{ text: string; isError: boolean }>({ text: "", isError: false });
  const [fallbackClipUrl, setFallbackClipUrl] = useState<string | null>(null);

  // Follow-up email
  const [fuDraft, setFuDraft] = useState<string | null>(null);
  const [fuBusy, setFuBusy] = useState(false);
  const [fuMsg, setFuMsg] = useState<{ text: string; isError: boolean }>({ text: "", isError: false });

  // Deal link
  const [selectedDealId, setSelectedDealId] = useState<string>("");
  const [dealMsg, setDealMsg] = useState<{ text: string; isError: boolean }>({ text: "", isError: false });

  // Speaker renames
  const [speakerNames, setSpeakerNames] = useState<Record<string, string>>({});
  const [repSpeaker, setRepSpeaker] = useState<string>("");
  const [spkBusy, setSpkBusy] = useState(false);
  const [spkMsg, setSpkMsg] = useState<{ text: string; isError: boolean }>({ text: "", isError: false });

  const audioRef = useRef<HTMLAudioElement>(null);
  const fuBoxRef = useRef<HTMLTextAreaElement>(null);
  const segRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const clipEndRef = useRef<number | null>(null);
  const pollRef = useRef<number | null>(null);
  const requestEpoch = useRef(0);
  const pendingSeekRef = useRef<number | null>(null);
  const deepLinkedRef = useRef<string | null>(null);

  const syncFromCall = useCallback((loaded: CallDetail) => {
    setCall(loaded);
    setSelectedDealId(loaded.deal?.id || "");
    const spks = loaded.speakers || [];
    const initialNames: Record<string, string> = {};
    for (const s of spks) initialNames[s] = s;
    setSpeakerNames(initialNames);
    setRepSpeaker(loaded.rep_speaker || spks[0] || "");
  }, []);

  const loadCall = useCallback(async () => {
    if (!id) return;
    const epoch = ++requestEpoch.current;
    if (pollRef.current !== null) {
      window.clearTimeout(pollRef.current);
      pollRef.current = null;
    }
    try {
      const loaded = await api.getCall(id);
      if (requestEpoch.current !== epoch) return;
      syncFromCall(loaded);
      setError(null);
      if (loaded.status === "queued" || loaded.status === "processing") {
        pollRef.current = window.setTimeout(() => {
          void loadCall();
        }, 4000);
      }
    } catch (err) {
      if (requestEpoch.current !== epoch) return;
      if (!handleAuthError(err)) {
        setError(err instanceof Error ? err.message : "Failed to load call");
      }
    }
  }, [id, handleAuthError, syncFromCall]);

  useEffect(() => {
    deepLinkedRef.current = null;
    pendingSeekRef.current = null;
    clipEndRef.current = null;
    setStageTab("transcript");
    setMediaError("");
    setCall(null);
    setError(null);
    setSel(null);
    setNoteBody("");
    setRailNoteBody("");
    setHitSegId(null);
    setPendingEvidenceJump(null);
    setFuDraft(null);
    setFuMsg({ text: "", isError: false });
    setDealMsg({ text: "", isError: false });
    setSpkMsg({ text: "", isError: false });
    setTranscriptQuery("");
    setPlaying(false);
    setCurrentTime(0);
    setMediaDuration(null);
    void loadCall();
    return () => {
      ++requestEpoch.current;
      if (pollRef.current !== null) {
        window.clearTimeout(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [loadCall]);

  useEffect(() => {
    api
      .listDeals()
      .then(setDeals)
      .catch((err) => {
        handleAuthError(err);
      });
  }, [handleAuthError]);

  const jump = useCallback((segId: number, startSeconds: number, play = true, scroll = true) => {
    if (!Number.isFinite(startSeconds) || startSeconds < 0) return;
    setMediaError("");
    setHitSegId(segId);
    setStageTab("transcript");
    setCurrentTime(startSeconds);
    const node = segRefs.current.get(segId);
    if (scroll && node && typeof node.scrollIntoView === "function") {
      node.scrollIntoView({ block: "center", behavior: "smooth" });
    }
    const audio = audioRef.current;
    if (audio) {
      // Set the desired start immediately for browsers that support pre-metadata
      // seeks; retry when metadata arrives so the exact cited position wins.
      if (Number.isFinite(audio.duration) && startSeconds > audio.duration) {
        setMediaError("The recording does not reach this transcript timestamp. Review the line instead.");
        pendingSeekRef.current = null;
        return;
      }
      pendingSeekRef.current = audio.readyState === 0 ? startSeconds : null;
      try { audio.currentTime = startSeconds; }
      catch { pendingSeekRef.current = startSeconds; }
      if (play && typeof audio.play === "function") {
        const res = audio.play();
        if (res && typeof res.catch === "function") {
          void res.catch(() => setMediaError("Playback could not start. Use Play recording to retry."));
        }
      }
    }
  }, []);

  // Apply ?line= or ?clip= deep links once call segments load
  useEffect(() => {
    if (!call || call.status !== "done") return;
    const key = `${call.id}:${searchParams.toString()}`;
    if (deepLinkedRef.current === key) return;
    deepLinkedRef.current = key;

    const lineParam = searchParams.get("line");
    if (lineParam !== null) {
      const lineNum = Number(lineParam);
      const hit = call.segments.find((s) => s.id === lineNum);
      if (hit) jump(hit.id, hit.start_s, false);
    }

    const clipParam = searchParams.get("clip");
    if (clipParam) {
      const m = clipParam.match(/^(\d+)-(\d+)$/);
      if (m) {
        const a = Number(m[1]);
        const b = Number(m[2]);
        if (call.segments[a]) {
          const to = Math.min(b, call.segments.length - 1);
          const from = Math.min(a, to);
          setSel({ from, to });
          jump(from, call.segments[from].start_s, false);
          clipEndRef.current = call.segments[to + 1]?.start_s ?? null;
        }
      }
    }
  }, [call, searchParams, jump]);

  const selectRange = (from: number | null, to = from) => {
    if (from === null || to === null) {
      setSel(null);
      setNoteBody("");
      setSelMsg({ text: "", isError: false });
      setFallbackClipUrl(null);
      return;
    }
    if (noteBody.trim() && sel && (Math.min(from, to) !== sel.from || Math.max(from, to) !== sel.to)) {
      setSelMsg({ text: "Save or clear the unsaved comment before changing the selected evidence.", isError: true });
      return;
    }
    setSel({ from: Math.min(from, to), to: Math.max(from, to) });
    setSelMsg({ text: "", isError: false });
    setFallbackClipUrl(null);
  };

  // Precompute per-segment topic tags from insights + trackers
  const { segTags, scrubberPins } = useMemo(() => {
    const tags = new Map<number, Array<{ label: string; severity: Severity }>>();
    const pins: Array<{ segment_id: number; start_s: number; label: string }> = [];
    const seenPinSeg = new Set<number>();

    if (!call) return { segTags: tags, scrubberPins: pins };

    const addTag = (segId: number, label: string, severity: Severity) => {
      const list = tags.get(segId) || [];
      if (!list.some((x) => x.label === label) && list.length < 3) {
        list.push({ label, severity });
        tags.set(segId, list);
      }
    };

    for (const ins of call.insights) {
      const shortTitle = ins.kind ? ins.kind.replace(/_/g, " ") : ins.title.split(":")[0];
      for (const ev of ins.evidence) {
        addTag(ev.segment_id, shortTitle, ins.severity);
        if (!seenPinSeg.has(ev.segment_id)) {
          seenPinSeg.add(ev.segment_id);
          pins.push({ segment_id: ev.segment_id, start_s: ev.start_s, label: ins.title });
        }
      }
    }
    for (const tr of call.trackers) {
      for (const hit of tr.hits) {
        addTag(hit.segment_id, tr.name, "info");
        if (!seenPinSeg.has(hit.segment_id)) {
          seenPinSeg.add(hit.segment_id);
          pins.push({ segment_id: hit.segment_id, start_s: hit.start_s, label: tr.name });
        }
      }
    }
    return { segTags: tags, scrubberPins: pins };
  }, [call]);

  const totalDur = useMemo(() => {
    if (mediaDuration && mediaDuration > 0) return mediaDuration;
    if (call?.duration_s && call.duration_s > 0) return call.duration_s;
    const segs = call?.segments || [];
    const lastSeg = segs[segs.length - 1];
    return Math.max(1, (lastSeg?.start_s ?? 0) + 15);
  }, [call, mediaDuration]);

  const filteredSegments = useMemo(() => {
    const segs = call?.segments || [];
    const q = transcriptQuery.trim().toLowerCase();
    if (!q) return segs;
    return segs.filter(
      (s) => s.text.toLowerCase().includes(q) || s.speaker.toLowerCase().includes(q),
    );
  }, [call, transcriptQuery]);

  useEffect(() => {
    if (pendingEvidenceJump === null || stageTab !== "transcript") return;
    const node = segRefs.current.get(pendingEvidenceJump);
    if (node) {
      node.focus({ preventScroll: true });
      if (typeof node.scrollIntoView === "function") {
        const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        node.scrollIntoView({ block: "center", behavior: reduceMotion ? "instant" : "smooth" });
      }
    }
    setPendingEvidenceJump(null);
  }, [pendingEvidenceJump, filteredSegments, stageTab]);

  if (error) {
    return (
      <>
        <Link to="/" className="btn ghost">
          <BackIcon /> All calls
        </Link>
        <p className="error" role="alert">{error}</p>
        <button className="btn" type="button" onClick={() => void loadCall()}>Check call status again</button>
      </>
    );
  }
  if (!call || call.id !== id) return <p className="meta" role="status">Loading…</p>;

  const gaps = call.unclear_audio ?? [];
  const partialTranscript = call.transcription_status === "partial" || gaps.length > 0;
  const transcriptRows = [
    ...filteredSegments.map(segment => ({ kind: "line" as const, start: segment.start_s, segment })),
    ...gaps.map((gap,index) => ({ kind: "gap" as const, start: gap.start_s, gap, index })),
  ].sort((a,b) => a.start-b.start || Number(a.kind === "line")-Number(b.kind === "line"));
  const preciseTime = (seconds: number) => `${fmtTime(Math.floor(seconds))}.${String(Math.floor((seconds%1)*1000+1e-6)).padStart(3,"0")}`;
  const speakers = call.speakers || [];
  const spkIndex = (name: string) => Math.max(0, speakers.indexOf(name)) % 2;
  const spkVar = (name: string) => (spkIndex(name) === 0 ? "var(--spk-a)" : "var(--spk-b)");
  const shareEntries = Object.entries(call.speaker_attribution === "unverified" || speakers.includes("Unverified speaker") ? {} : call.talk_share || {});

  const unverifiedSpeakers = call.speaker_attribution === "unverified" || speakers.includes("Unverified speaker");
  const st = !unverifiedSpeakers && call.stats && "score" in call.stats ? call.stats : null;
  const repName = st?.rep || call.rep_speaker || speakers[0] || "Rep";
  const repSharePct =
    call.talk_share && call.talk_share[repName] != null
      ? Math.round(call.talk_share[repName] * 100)
      : null;

  const linkedDeal = deals.find((d) => d.id === selectedDealId) || null;

  const handleRerun = async () => {
    setRerunBusy(true);
    setActionError("");
    try {
      const updated = await api.reanalyzeCall(call.id);
      syncFromCall(updated);
    } catch (err) {
      if (!handleAuthError(err)) {
        setActionError(err instanceof Error ? err.message : "Re-analysis failed");
      }
    } finally {
      setRerunBusy(false);
    }
  };

  const handleDeleteCall = () => {
    setConfirmState({
      title: "Delete call?",
      message: "Delete this call, its transcript, insights and recording? This cannot be undone.",
      confirmLabel: "Delete call",
      danger: true,
      onConfirm: async () => {
        setDeleteBusy(true);
        try {
          await api.deleteCall(call.id);
          navigate("/");
        } catch (err) {
          if (!handleAuthError(err)) {
            setActionError(err instanceof Error ? err.message : "Delete failed");
            setDeleteBusy(false);
          }
        }
      },
    });
  };

  const submitComment = async (segmentId: number, body: string, clearFn: () => void) => {
    if (!body.trim()) return;
    setCommentBusy(true);
    try {
      const c = await api.addComment(call.id, segmentId, body);
      setCall((prev) => (prev ? { ...prev, comments: [...prev.comments, c] } : prev));
      clearFn();
      setSelMsg({ text: "Comment added.", isError: false });
    } catch (err) {
      if (!handleAuthError(err)) {
        setSelMsg({ text: err instanceof Error ? err.message : "Failed to add comment", isError: true });
      }
    } finally {
      setCommentBusy(false);
    }
  };

  const handleAddComment = () => {
    if (!sel) return;
    void submitComment(sel.from, noteBody, () => setNoteBody(""));
  };

  const handleRailCommentSubmit = (e: FormEvent) => {
    e.preventDefault();
    const targetSegId = sel?.from ?? hitSegId ?? call.segments[0]?.id;
    if (targetSegId === undefined) return;
    void submitComment(targetSegId, railNoteBody, () => setRailNoteBody(""));
  };

  const handleDeleteComment = (commentId: string) => {
    setConfirmState({
      title: "Delete comment?",
      message: "Delete this comment?",
      confirmLabel: "Delete",
      danger: true,
      onConfirm: async () => {
        try {
          await api.deleteComment(call.id, commentId);
          setCall((prev) =>
            prev ? { ...prev, comments: prev.comments.filter((c) => c.id !== commentId) } : prev,
          );
        } catch (err) {
          if (!handleAuthError(err)) {
            setSelMsg({ text: err instanceof Error ? err.message : "Delete failed", isError: true });
          }
        }
      },
    });
  };

  const handleCopyClip = async () => {
    if (!sel) return;
    const url = `${window.location.origin}${window.location.pathname}#/calls/${encodeURIComponent(call.id)}?clip=${sel.from}-${sel.to}`;
    try {
      await navigator.clipboard.writeText(url);
      setFallbackClipUrl(null);
      setSelMsg({ text: "Clip link copied. People in your organization can open it.", isError: false });
    } catch {
      setFallbackClipUrl(url);
    }
  };

  const handleDealChange = async (dealId: string) => {
    setSelectedDealId(dealId);
    setDealMsg({ text: "Saving…", isError: false });
    try {
      const r = await api.linkCallDeal(call.id, dealId || null);
      setCall((prev) =>
        prev
          ? {
              ...prev,
              deal: r.deal ? { id: r.deal.id, name: r.deal.name } : null,
            }
          : prev,
      );
      setDealMsg({
        text: !r.deal
          ? "Unlinked."
          : r.crm_note === "logged"
            ? "Linked; summary logged in the CRM."
            : r.crm_note
              ? `Linked, but the CRM note ${r.crm_note}`
              : "Linked.",
        isError: Boolean(r.crm_note?.startsWith("failed")),
      });
    } catch (err) {
      if (!handleAuthError(err)) {
        setDealMsg({ text: err instanceof Error ? err.message : "Failed to update deal", isError: true });
      }
    }
  };

  const handleDraftFollowUp = async () => {
    setShowFollowUp(true);
    setFuBusy(true);
    setFuMsg({ text: "Drafting…", isError: false });
    try {
      const r = await api.followUp(call.id);
      setFuDraft(r.email);
      setFuMsg({
        text:
          r.source === "llm"
            ? "Written by the model from the transcript. Check it before sending."
            : "Built from the insights. Edit before sending.",
        isError: false,
      });
    } catch (err) {
      if (!handleAuthError(err)) {
        setFuMsg({ text: err instanceof Error ? err.message : "Failed to draft email", isError: true });
      }
    } finally {
      setFuBusy(false);
    }
  };

  const handleCopyFollowUp = async () => {
    if (fuDraft === null) return;
    try {
      await navigator.clipboard.writeText(fuDraft);
      setFuMsg({ text: "Copied.", isError: false });
    } catch {
      fuBoxRef.current?.select();
      setFuMsg({ text: "Press Ctrl/Cmd+C to copy.", isError: false });
    }
  };

  const handleSaveSpeakers = async (e: FormEvent) => {
    e.preventDefault();
    const names: Record<string, string> = {};
    for (const orig of speakers) {
      const next = (speakerNames[orig] || "").trim();
      if (next && next !== orig) names[orig] = next;
    }
    const effectiveRep = (speakerNames[repSpeaker] || "").trim() || repSpeaker;
    setSpkBusy(true);
    setSpkMsg({ text: "Saving…", isError: false });
    try {
      const updated = await api.updateSpeakers(call.id, { names, rep: effectiveRep || null });
      syncFromCall(updated);
      setSpkMsg({ text: "", isError: false });
    } catch (err) {
      if (!handleAuthError(err)) {
        setSpkMsg({ text: err instanceof Error ? err.message : "Failed to save speakers", isError: true });
      }
    } finally {
      setSpkBusy(false);
    }
  };

  const togglePlay = () => {
    const audio = audioRef.current;
    if (!audio || !call.recording_link) return;
    if (playing) {
      if (typeof audio.pause === "function") audio.pause();
      setPlaying(false);
    } else if (typeof audio.play === "function") {
      const res = audio.play();
      if (res && typeof res.catch === "function") {
        void res.catch(() => {});
      }
    }
  };

  const seekBy = (delta: number) => {
    const next = Math.max(0, Math.min(totalDur, currentTime + delta));
    setCurrentTime(next);
    if (audioRef.current) audioRef.current.currentTime = next;
  };

  const cycleSpeed = () => {
    const nextIdx = (speedIdx + 1) % SPEEDS.length;
    setSpeedIdx(nextIdx);
    if (audioRef.current) audioRef.current.playbackRate = SPEEDS[nextIdx];
  };

  const handleScrubClick = (e: MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (!rect.width) return;
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const target = ratio * totalDur;
    setCurrentTime(target);
    if (audioRef.current) audioRef.current.currentTime = target;
  };

  const renderInsightCard = (item: Pick<InsightItem, "title" | "detail" | "severity" | "evidence">, idx: number, group = "insights") => (
    <div key={`${item.title}-${idx}`} className={`insight s-${item.severity}`}>
      <div className="title">{item.title}</div>
      {item.detail && <div className="why">{item.detail}</div>}
      {item.evidence.map((ev, evIdx) => (
        <button
          key={`${ev.segment_id}-${evIdx}`}
          type="button"
          className="ev call-evidence"
          aria-label={`Jump to ${fmtTime(ev.start_s)}, ${ev.speaker}`}
          aria-describedby={`ev-quote-${group}-${item.severity}-${idx}-${evIdx}`}
          onClick={() => {
            if (!filteredSegments.some((segment) => segment.id === ev.segment_id)) {
              setTranscriptQuery("");
            }
            jump(ev.segment_id, ev.start_s, true, false);
            setPendingEvidenceJump(ev.segment_id);
          }}
        >
          <span className="call-evidence-meta">
            <span className="ts">{fmtTime(ev.start_s)}</span>
            <span className="speaker">{ev.speaker}</span>
          </span>
          <span className="call-evidence-quote" id={`ev-quote-${group}-${item.severity}-${idx}-${evIdx}`}>{`“${ev.quote}”`}</span>
          <span className="call-evidence-action" aria-hidden="true">Jump to transcript</span>
        </button>
      ))}
    </div>
  );

  const selStartSegment = sel ? call.segments.find((s) => s.id === sel.from) ?? call.segments[sel.from] : null;
  const selEndSegment = sel ? call.segments.find((s) => s.id === sel.to) ?? call.segments[sel.to] : null;
  const progressPct = Math.max(0, Math.min(100, (currentTime / totalDur) * 100));

  return (
    <>
      <header className="call-topbar call-review-header">
        <Link to="/" className="call-review-back no-print">
          <BackIcon /> All calls
        </Link>
        <div className="call-review-heading">
          <h1>{call.call_id || shortId(call.id)}</h1>
          <div className="call-review-meta">
            <StatusTag status={partialTranscript ? "partial" : call.status} />
            <Chip severity="info">{call.source}</Chip>
            <span className="meta">
              {call.duration_s == null ? "Length unknown" : fmtTime(call.duration_s)}
              {" · Added "}{fmtDate(call.created_at)}
            </span>
          </div>
        </div>
        <div className="call-review-actions no-print">
          {actionError && <span className="msg error" role="alert">{actionError}</span>}
          {call.status === "done" && (
            <>
              <button className="btn" type="button" onClick={() => {
                const panel = document.getElementById("call-coaching-actions");
                panel?.scrollIntoView({ block: "start" });
                panel?.focus({ preventScroll: true });
              }}>Coaching actions</button>
              <button className="btn" type="button" onClick={() => window.print()}>
                Print
              </button>
              <button
                className="btn"
                type="button"
                disabled={rerunBusy}
                title="Apply current settings (competitor list, rules, LLM) to this call"
                onClick={handleRerun}
              >
                {rerunBusy ? "Re-analyzing…" : "Re-run analysis"}
              </button>
            </>
          )}
          {me?.admin && (
            <button className="btn danger" type="button" disabled={deleteBusy} onClick={handleDeleteCall}>
              Delete call
            </button>
          )}
        </div>
      </header>

      {call.status !== "done" ? (
        <div className="panel">
          {call.status === "failed" ? (
            <>
              <p className="error">{call.error || "Processing failed."}</p>
              <Link to="/imports?status=failed">View failed imports and retry</Link>
            </>
          ) : (
            <div role="status">
              <h2>{call.status === "queued" ? "Recording queued" : "Analyzing your recording"}</h2>
              <p>{call.status === "queued" ? "Your upload is saved and waiting for transcription." : "ReplayCue is transcribing the audio and finding evidence."} This page updates automatically.</p>
              <Link to="/imports">Open Imports</Link>
            </div>
          )}
        </div>
      ) : (
        <>
        {searchParams.get("first") === "1" && <section className="panel first-call-ready">
          <div><h2>{partialTranscript ? "Your first call has a partial transcript" : "Your first call is ready"}</h2><p>{partialTranscript ? "Review the marked unclear audio before relying on the transcript." : "Choose an evidence quote to jump to the exact line in the transcript."}</p></div>
          <Link className="btn" to="/reviews">Open Review Inbox</Link>
        </section>}
        <div className={`call-workspace call-review${expanded ? " expanded" : ""}`}>
          {/* Center stage: Transcript / Summary tabs, segment cards, interactive player + speaker tracks */}
          <section className="stage-panel" aria-label="Recording and transcript">
            <div className="call-stage-title">
              <h2 className="call-rail-heading">Recording &amp; transcript</h2>
              <span className="call-panel-note">{call.segments.length} {call.segments.length === 1 ? "line" : "lines"}</span>
            </div>
            {partialTranscript && <div className="partial-transcript-notice" role="status">
              <strong>Partial transcript</strong>
              <p>{gaps.length} unclear {gaps.length === 1 ? "interval" : "intervals"}. Uncertain words were not guessed. {stageTab === "outcomes" ? "Review remains incomplete." : "Select a marker to listen to the original audio."}</p>
            </div>}
            <div className="stage-head no-print">
              <div className="seg-ctl" role="group" aria-label="Stage view">
                <button
                  type="button"
                  aria-pressed={stageTab === "transcript"}
                  onClick={() => setStageTab("transcript")}
                >
                  Transcript
                </button>
                <button
                  type="button"
                  aria-pressed={stageTab === "outcomes"}
                  onClick={() => setStageTab("outcomes")}
                >
                  Outcomes
                </button>
                <button
                  type="button"
                  aria-pressed={stageTab === "summary"}
                  onClick={() => setStageTab("summary")}
                >
                  Summary
                </button>
              </div>
              <button
                type="button"
                className="btn ghost"
                aria-label={expanded ? "Show side inspector" : "Expand transcript"}
                title={expanded ? "Show side inspector" : "Expand transcript"}
                onClick={() => setExpanded((v) => !v)}
              >
                <ExpandIcon />
              </button>
            </div>

            {stageTab !== "outcomes" && <div className="search-box no-print">
              <SearchIcon />
              <input
                type="search"
                aria-label="Search within transcript"
                placeholder="Search within transcript"
                value={transcriptQuery}
                onChange={(e) => setTranscriptQuery(e.target.value)}
              />
            </div>}

            {stageTab !== "outcomes" && sel && selStartSegment && selEndSegment && (
              <div className="selbar no-print">
                <div className="row-actions" style={{ marginTop: 0 }}>
                  <span className="meta">
                    {sel.from === sel.to
                      ? `Line at ${fmtTime(selStartSegment.start_s)}`
                      : `Lines ${fmtTime(selStartSegment.start_s)}–${fmtTime(selEndSegment.start_s)}`}
                  </span>
                  <span className="spacer" />
                  <button type="button" className="link" title="Clear selection and unsaved comment" onClick={() => selectRange(null)}>
                    Clear
                  </button>
                </div>
                <textarea
                  aria-label="Comment"
                  maxLength={2000}
                  style={{ minHeight: 70, fontFamily: "inherit" }}
                  placeholder="Coaching note on this line, e.g. “Good discovery question; next time ask about budget too.”"
                  value={noteBody}
                  onChange={(e) => setNoteBody(e.target.value)}
                />
                <div className="row-actions">
                  <button
                    type="button"
                    className="btn primary"
                    disabled={commentBusy}
                    onClick={handleAddComment}
                  >
                    {sel.from === sel.to ? "Comment" : `Comment on ${fmtTime(selStartSegment.start_s)}`}
                  </button>
                  <button type="button" className="btn" onClick={handleCopyClip}>
                    Copy clip link
                  </button>
                  <span className={selMsg.isError ? "msg error" : "msg"} role="status">
                    {selMsg.text}
                  </span>
                </div>
                {fallbackClipUrl && (
                  <div style={{ marginTop: 8 }}>
                    <label htmlFor="clip-fallback-url" style={{ marginTop: 0 }}>
                      Copy this clip link:
                    </label>
                    <input
                      id="clip-fallback-url"
                      type="text"
                      readOnly
                      value={fallbackClipUrl}
                      onFocus={(e) => e.target.select()}
                    />
                  </div>
                )}
              </div>
            )}

            {stageTab === "outcomes" ? <ReviewOutcomes
              result={call.review_cues}
              segments={call.segments}
              hasRecording={Boolean(call.recording_link)}
              partial={partialTranscript}
              unverified={unverifiedSpeakers}
              onTranscript={() => setStageTab("transcript")}
              onReview={segment => {
                if (noteBody.trim() && sel && sel.from !== segment.id) {
                  setStageTab("transcript");
                  setSelMsg({ text: "Save or clear the unsaved comment before changing the selected evidence.", isError: true });
                  return;
                }
                setTranscriptQuery("");
                selectRange(segment.id);
                clipEndRef.current = null;
                jump(segment.id, segment.start_s, Boolean(call.recording_link), false);
                setPendingEvidenceJump(segment.id);
              }}
            /> : stageTab === "summary" ? (
              <div className="summary-preview">
                <h3>
                  <SparklesIcon /> {partialTranscript ? "Transcript status" : "AI Call Summary"}
                </h3>
                <p>{call.summary || "No summary generated for this call yet."}</p>
              </div>
            ) : (
              <div className="transcript-cards" tabIndex={0} aria-label="Transcript">
                {transcriptRows.length === 0 ? (
                  <p className="empty">No transcript lines match your search.</p>
                ) : (
                  transcriptRows.map((row) => {
                    if (row.kind === "gap") return <div key={`gap-${row.index}`} className="seg-card unclear-audio-card" role="note">
                      <div className="seg-card-top">
                        <button type="button" className="ts" aria-label={`Listen to unclear audio at ${preciseTime(row.gap.start_s)}`} disabled={!call.recording_link}
                          onClick={() => { if (!noteBody.trim()) selectRange(null); jump(-1,row.gap.start_s,true,false); }}>{preciseTime(row.gap.start_s)} – {preciseTime(row.gap.end_s)}</button>
                        <strong>Unclear audio</strong>
                      </div>
                      <div className="seg-body">[Untranscribed interval — listen to the recording]</div>
                    </div>;
                    const s = row.segment;
                    const segComments = call.comments.filter((c) => c.segment_id === s.id);
                    const isPicked = Boolean(sel && s.id >= sel.from && s.id <= sel.to);
                    const isHit = hitSegId === s.id;
                    const tags = segTags.get(s.id) || [];
                    return (
                      <div
                        key={s.id}
                        id={`seg-${s.id}`}
                        tabIndex={-1}
                        ref={(node) => {
                          if (node) segRefs.current.set(s.id, node);
                          else segRefs.current.delete(s.id);
                        }}
                        className={`seg-card${isHit ? " hit" : ""}${isPicked ? " picked" : ""}`}
                      >
                        <div className="seg-card-top">
                          <button
                            className="ts"
                            type="button"
                            title={`${call.recording_link ? "Play from here" : "Select"}. Shift-click another line to select a range.`}
                            onClick={(e) => {
                              selectRange(e.shiftKey && sel ? sel.from : s.id, s.id);
                              jump(s.id, s.start_s, !e.shiftKey);
                            }}
                          >
                            {fmtTime(s.start_s)}
                          </button>
                          <span className={`speaker spk-${spkIndex(s.speaker)}`}>{`${s.speaker}:`}</span>
                          {tags.length > 0 && (
                            <div className="seg-tags">
                              {tags.map((tag) => (
                                <Chip key={tag.label} severity={tag.severity}>
                                  {tag.label}
                                </Chip>
                              ))}
                            </div>
                          )}
                        </div>
                        <div className="seg-body">{s.text}</div>
                        {segComments.length > 0 && (
                          <div className="comments">
                            {segComments.map((c) => {
                              const canDelete = Boolean(me && (me.admin || (me.subject ?? me.actor) === c.author_subject));
                              return (
                                <div key={c.id} className="comment">
                                  <div className="meta">
                                    {`${formatActor(c.author)} · ${fmtDate(c.created_at)} `}
                                    {canDelete && (
                                      <button
                                        type="button"
                                        className="link"
                                        aria-label="Delete comment"
                                        onClick={() => handleDeleteComment(c.id)}
                                      >
                                        Delete
                                      </button>
                                    )}
                                  </div>
                                  <div>{c.body}</div>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            )}

            {(call.recording_link || call.segments.length > 0) && (
              <div className="player-card no-print">
                {call.recording_link && (
                  <audio
                    ref={audioRef}
                    preload="metadata"
                    src={apiUrl(call.recording_link)}
                    onLoadedMetadata={() => {
                      const audio = audioRef.current;
                      if (!audio) return;
                      const d = audio.duration;
                      if (d && Number.isFinite(d)) setMediaDuration(d);
                      const pending = pendingSeekRef.current;
                      pendingSeekRef.current = null;
                      if (pending !== null) {
                        if (Number.isFinite(d) && pending > d) {
                          audio.pause();
                          setMediaError("The recording does not reach this transcript timestamp. Review the line instead.");
                        } else {
                          try { audio.currentTime = pending; }
                          catch { setMediaError("Couldn't seek to this timestamp. Use the timeline to retry."); }
                        }
                      }
                    }}
                    onError={() => { setPlaying(false); setMediaError("Original audio is unavailable. You can still review the transcript."); }}
                    onPlay={() => { setPlaying(true); setMediaError(""); }}
                    onPause={() => setPlaying(false)}
                    onEnded={() => setPlaying(false)}
                    onTimeUpdate={() => {
                      const audio = audioRef.current;
                      if (!audio) return;
                      setCurrentTime(audio.currentTime);
                      if (clipEndRef.current != null && audio.currentTime >= clipEndRef.current) {
                        audio.pause();
                        clipEndRef.current = null;
                      }
                    }}
                  />
                )}

                {mediaError && <p className="error" role="alert">{mediaError}</p>}
                <div className="player-controls">
                  <button
                    type="button"
                    className="speed-pill"
                    aria-label="Playback speed"
                    onClick={cycleSpeed}
                  >
                    {SPEEDS[speedIdx]}x
                  </button>

                  {call.recording_link && (
                    <>
                      <button
                        type="button"
                        className="btn ghost"
                        aria-label="Back 10 seconds"
                        onClick={() => seekBy(-10)}
                      >
                        <SkipBackIcon />
                      </button>
                      <button
                        type="button"
                        className="play-btn"
                        aria-label={playing ? "Pause recording" : "Play recording"}
                        onClick={togglePlay}
                      >
                        {playing ? <PauseIcon /> : <PlayIcon />}
                      </button>
                      <button
                        type="button"
                        className="btn ghost"
                        aria-label="Forward 10 seconds"
                        onClick={() => seekBy(10)}
                      >
                        <SkipForwardIcon />
                      </button>
                    </>
                  )}

                  <div className="scrubber-wrap">
                    <span className="mono meta">{fmtTime(Math.floor(currentTime))}</span>
                    <div
                      className="scrubber-bar"
                      role="slider"
                      aria-label="Call timeline"
                      aria-valuemin={0}
                      aria-valuemax={Math.round(totalDur)}
                      aria-valuenow={Math.round(currentTime)}
                      tabIndex={0}
                      onClick={handleScrubClick}
                    >
                      <div className="scrubber-fill" style={{ width: `${progressPct.toFixed(1)}%` }} />
                      {scrubberPins.slice(0, 8).map((pin) => {
                        const left = Math.max(2, Math.min(98, (pin.start_s / totalDur) * 100));
                        return (
                          <button
                            key={`${pin.segment_id}-${pin.label}`}
                            type="button"
                            className="scrubber-pin"
                            style={{ left: `${left.toFixed(1)}%` }}
                            title={`${fmtTime(pin.start_s)} — ${pin.label}`}
                            aria-label={`Jump to pin at ${fmtTime(pin.start_s)}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              jump(pin.segment_id, pin.start_s);
                            }}
                          >
                            ★
                          </button>
                        );
                      })}
                    </div>
                    <span className="mono meta">{fmtTime(Math.round(totalDur))}</span>
                  </div>
                </div>

                {!unverifiedSpeakers && speakers.length > 0 && call.segments.length > 0 && (
                  <div className="speaker-tracks" aria-label="Speaker timeline">
                    {speakers.slice(0, 4).map((spk) => {
                      const turns = call.segments
                        .map((seg, i) => ({
                          seg,
                          nextStart: call.segments[i + 1]?.start_s ?? Math.min(totalDur, seg.start_s + 12),
                        }))
                        .filter((item) => item.seg.speaker === spk);

                      return (
                        <div key={spk} className="spk-track-row">
                          <span className="spk-track-name" title={spk}>
                            {spk}
                          </span>
                          <div className="spk-track-lane">
                            {turns.map(({ seg, nextStart }) => {
                              const leftPct = Math.max(0, Math.min(98, (seg.start_s / totalDur) * 100));
                              const widthPct = Math.max(
                                1.5,
                                Math.min(100 - leftPct, ((nextStart - seg.start_s) / totalDur) * 100),
                              );
                              return (
                                <button
                                  key={seg.id}
                                  type="button"
                                  className={`spk-turn-bar t-${spkIndex(spk)}`}
                                  style={{ left: `${leftPct.toFixed(1)}%`, width: `${widthPct.toFixed(1)}%` }}
                                  title={`${spk} at ${fmtTime(seg.start_s)}`}
                                  aria-label={`Play ${spk} turn at ${fmtTime(seg.start_s)}`}
                                  onClick={() => jump(seg.id, seg.start_s)}
                                />
                              );
                            })}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </section>

          {/* Evidence inspector: select a quote to find it in the transcript */}
          {!expanded && (
            <aside className="rail-panel call-evidence-rail" aria-label="Insights and comments">
              <div>
                <h2 className="call-rail-heading">Call evidence</h2>
                <p className="call-panel-note">Choose a quote to find it in the transcript.</p>
              </div>
              <div className="seg-ctl no-print" role="group" aria-label="Inspector tab">
                <button
                  type="button"
                  aria-pressed={rightTab === "highlights"}
                  onClick={() => setRightTab("highlights")}
                >
                  Highlights
                </button>
                <button
                  type="button"
                  aria-pressed={rightTab === "comments"}
                  onClick={() => setRightTab("comments")}
                >
                  Comments
                  {call.comments.length > 0 && <span className="notif-dot" />}
                </button>
              </div>

              {rightTab === "highlights" ? (
                <>
                  {call.insights.length ? (
                    <div>
                      {GROUPS.map(([title, sevs]) => {
                        const items = call.insights.filter((i) => sevs.includes(i.severity));
                        if (!items.length) return null;
                        return (
                          <section key={title} className="group" aria-label={title}>
                            <h2 className="group-title">
                              {title}
                              <Chip severity={sevs[0]}>{String(items.length)}</Chip>
                            </h2>
                            {items.map((item, index) => renderInsightCard(item, index))}
                          </section>
                        );
                      })}
                    </div>
                  ) : (
                    <p className="empty">No insights for this call.</p>
                  )}

                  {call.trackers.length > 0 && (
                    <section className="group" aria-label="Trackers">
                      <h2 className="group-title">
                        Trackers
                        <Chip severity="info">{String(call.trackers.length)}</Chip>
                      </h2>
                      {call.trackers.map((t, idx) =>
                        renderInsightCard(
                          {
                            title: `${t.name}: ${t.count} mention${t.count === 1 ? "" : "s"}`,
                            detail: null,
                            severity: "info",
                            evidence: t.hits,
                          },
                          idx,
                          "trackers",
                        ),
                      )}
                    </section>
                  )}
                </>
              ) : (
                <div>
                  {call.comments.length === 0 ? (
                    <p className="empty">No comments yet. Select a line or add one below.</p>
                  ) : (
                    call.comments.map((c) => {
                      const seg = call.segments.find((s) => s.id === c.segment_id);
                      const canDelete = Boolean(me && (me.admin || (me.subject ?? me.actor) === c.author_subject));
                      return (
                        <div key={c.id} className="comment" style={{ marginTop: 0, marginBottom: 8 }}>
                          <div className="meta">
                            {`${formatActor(c.author)} · ${fmtDate(c.created_at)} `}
                            {seg && (
                              <button
                                type="button"
                                className="link"
                                style={{ marginRight: 6 }}
                                onClick={() => jump(seg.id, seg.start_s, false)}
                              >
                                {fmtTime(seg.start_s)}
                              </button>
                            )}
                            {canDelete && (
                              <button
                                type="button"
                                className="link"
                                aria-label="Delete comment"
                                onClick={() => handleDeleteComment(c.id)}
                              >
                                Delete
                              </button>
                            )}
                          </div>
                          <div>{c.body}</div>
                        </div>
                      );
                    })
                  )}

                  {call.segments.length > 0 && (
                    <form onSubmit={handleRailCommentSubmit} style={{ marginTop: 12 }}>
                      <label htmlFor="rail-comment-box" style={{ marginTop: 0 }}>
                        Add coaching note
                      </label>
                      <textarea
                        id="rail-comment-box"
                        maxLength={2000}
                        style={{ minHeight: 68, fontFamily: "inherit" }}
                        placeholder="Add a comment on this call…"
                        value={railNoteBody}
                        onChange={(e) => setRailNoteBody(e.target.value)}
                      />
                      <div className="row-actions">
                        <button className="btn primary" type="submit" disabled={commentBusy || !railNoteBody.trim()}>
                          Post comment
                        </button>
                      </div>
                    </form>
                  )}
                </div>
              )}
            </aside>
          )}

          {/* Supporting rail: Participants, CRM Info, Call Details, Follow-up, Speakers */}
          <aside className="rail-panel call-context" aria-label="Call details and CRM">
            <div className="call-context-heading">
              <h2 className="call-rail-heading">Call context</h2>
              <p className="call-panel-note">Participants, deal information, and follow-up.</p>
            </div>
            <div className="rail-section">
              <div className="rail-title">
                <span>Participants</span>
                {!unverifiedSpeakers && <span className="mono">{speakers.length} total</span>}
              </div>
              {unverifiedSpeakers ? <p className="meta" role="status">Speaker identities are unverified. The recording has been transcribed without automatic speaker labels.</p> : <div className="avatars" aria-label="Speakers on call">
                {speakers.slice(0, 4).map((spk) => (
                  <span
                    key={spk}
                    className={`avatar-circle av-${spkIndex(spk)}`}
                    title={spk}
                  >
                    {initials(spk)}
                  </span>
                ))}
                {speakers.length > 4 && (
                  <span className="avatar-circle">+{speakers.length - 4}</span>
                )}
              </div>}
            </div>

            <div className="rail-section">
              <label htmlFor="call-deal" className="rail-title" style={{ marginTop: 0 }}>
                CRM Info
              </label>
              <select
                id="call-deal"
                aria-label="Deal"
                value={selectedDealId}
                onChange={(e) => void handleDealChange(e.target.value)}
              >
                <option value="">No deal</option>
                {deals.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.source === "manual" ? d.name : `${d.name} (${d.source})`}
                  </option>
                ))}
              </select>
              {dealMsg.text && (
                <div className={dealMsg.isError ? "msg error" : "msg"} role="status" style={{ marginTop: 6 }}>
                  {dealMsg.text}
                </div>
              )}
              {call.deal && (
                <div style={{ marginTop: 8 }}>
                  <div className="crm-row">
                    <span className="crm-k">Deal</span>
                    <span className="crm-v">
                      <Link to={`/deals/${encodeURIComponent(call.deal.id)}`}>{call.deal.name}</Link>
                    </span>
                  </div>
                  {linkedDeal?.stage && (
                    <div className="crm-row">
                      <span className="crm-k">Stage</span>
                      <span className="crm-v">{linkedDeal.stage}</span>
                    </div>
                  )}
                  {linkedDeal && linkedDeal.amount != null && (
                    <div className="crm-row">
                      <span className="crm-k">Amount</span>
                      <span className="crm-v mono">{money(linkedDeal.amount)}</span>
                    </div>
                  )}
                  {linkedDeal && (
                    <div className="crm-row">
                      <span className="crm-k">Deal Alerts</span>
                      <span className="crm-v">{linkedDeal.risks.length} Warnings</span>
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="rail-section call-context-metrics">
              <div className="rail-title">
                <span>Call details</span>
              </div>
              {unverifiedSpeakers ? <p className="meta">Speaker-specific metrics, scores and follow-up drafts are unavailable for this recording.</p> : <div className="rep-pill">
                <span className="dot" />
                <span>{repName}</span>
                <span className="meta" style={{ marginLeft: "auto" }}>Primary rep</span>
              </div>}

              {shareEntries.length > 0 && (
                <div style={{ marginBottom: 10 }}>
                  <div
                    className="talk"
                    role="img"
                    aria-label={shareEntries.map(([w, v]) => `${w} ${Math.round(v * 100)}%`).join(", ")}
                  >
                    {shareEntries.map(([who, v]) => (
                      <span
                        key={who}
                        style={{ width: `${(v * 100).toFixed(1)}%`, background: spkVar(who) }}
                      />
                    ))}
                  </div>
                  <div className="legend">
                    {shareEntries.map(([who, v]) => (
                      <span key={who}>
                        <i style={{ background: spkVar(who) }} />
                        {`${who} ${Math.round(v * 100)}%`}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {st && (
                <>
                  <h2 style={{ fontSize: 14, margin: "8px 0 6px" }}>{`Call score ${st.score}/100`}</h2>
                  {repSharePct !== null && (
                    <div className="crm-row">
                      <span className="crm-k">Talk / Listen ratio</span>
                      <span className="crm-v mono">{repSharePct}%</span>
                    </div>
                  )}
                  <div className="crm-row">
                    <span className="crm-k">Longest Monologue</span>
                    <span className="crm-v mono">{fmtTime(st.longest_monologue_s)}</span>
                  </div>
                  <div className="crm-row">
                    <span className="crm-k">Questions</span>
                    <span className="crm-v mono">{st.questions}</span>
                  </div>
                  <div className="crm-row">
                    <span className="crm-k">Switches / min</span>
                    <span className="crm-v mono">{st.switches_per_min}</span>
                  </div>
                  {st.rubric && (
                    <table className="rubric" style={{ marginTop: 8 }}>
                      <tbody>
                        {st.rubric.map((r) => (
                          <tr key={r.label}>
                            <td>{r.label}</td>
                            <td className="meta mono" style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                              {`${r.points} / ${r.weight}`}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {st.playbook && (
                    <section className="playbook-result" aria-label="Team playbook evaluation">
                      <div className="playbook-result-heading">
                        <h3>{st.playbook.name}</h3>
                        <span className="meta">Version {st.playbook.version}</span>
                      </div>
                      {st.playbook.status === "not_evaluated" ? (
                        <>
                          <p className="meta" role="status">{st.playbook.reason}</p>
                          <ul className="playbook-not-evaluated-list">
                            {st.playbook.rubric?.map((criterion) => <li key={criterion.key}>{criterion.label} · {criterion.weight} pts</li>)}
                          </ul>
                        </>
                      ) : (
                        <>
                          <p className="playbook-result-score">AI playbook score <strong>{st.playbook.score ?? "—"}{st.playbook.score !== null && st.playbook.score !== undefined ? "/100" : ""}</strong></p>
                          <div className="playbook-result-criteria">
                            {st.playbook.rubric?.map((criterion) => (
                              <article className="playbook-result-criterion" key={criterion.key}>
                                <div className="playbook-result-criterion-heading">
                                  <strong>{criterion.label}</strong>
                                  <div className="playbook-result-ratings">
                                    <span className={`playbook-rating rating-${criterion.rating ?? "unavailable"}`}>AI: {criterion.rating?.replaceAll("_", " ") ?? "not evaluated"}</span>
                                  </div>
                                </div>
                                <p>{criterion.explanation}</p>
                                <p className="meta">{criterion.points === null ? "Not counted in score" : `${criterion.points} / ${criterion.weight} points`}</p>
                                {criterion.evidence.map((evidence, index) => (
                                  <button className="playbook-evidence" type="button" key={`${evidence.segment_id}-${index}`} onClick={() => jump(evidence.segment_id, evidence.start_s, true, false)}>
                                    <span className="mono">{fmtTime(evidence.start_s)} · {evidence.speaker}</span>
                                    <span>“{evidence.quote}”</span>
                                    <span className="playbook-evidence-action">Jump to transcript</span>
                                  </button>
                                ))}
                                <PlaybookReviewControl
                                  callId={call.id}
                                  version={st.playbook?.version ?? 0}
                                  criterionKey={criterion.key}
                                  label={criterion.label}
                                  review={call.playbook_reviews?.find((item) => item.criterion_key === criterion.key)}
                                  admin={me?.admin ?? false}
                                />
                              </article>
                            ))}
                          </div>
                        </>
                      )}
                    </section>
                  )}
                </>
              )}
            </div>

            {!unverifiedSpeakers && call.segments.length > 0 && (
              <div className="rail-section no-print">
                <div className="rail-title">
                  <span>Follow-up</span>
                </div>
                <div className="row-actions" style={{ marginTop: 0 }}>
                  <button className="btn" type="button" disabled={fuBusy} onClick={handleDraftFollowUp}>
                    Draft follow-up email
                  </button>
                  {fuDraft !== null && (
                    <button className="btn ghost" type="button" onClick={handleCopyFollowUp}>
                      Copy
                    </button>
                  )}
                </div>
                {(showFollowUp || fuDraft !== null) && (
                  <>
                    {fuDraft !== null && (
                      <textarea
                        ref={fuBoxRef}
                        aria-label="Follow-up email draft"
                        style={{ minHeight: 160, fontFamily: "inherit", marginTop: 8 }}
                        value={fuDraft}
                        onChange={(e) => setFuDraft(e.target.value)}
                      />
                    )}
                    {fuMsg.text && (
                      <div className={fuMsg.isError ? "msg error" : "msg"} role="status" style={{ marginTop: 6 }}>
                        {fuMsg.text}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}

            {!unverifiedSpeakers && speakers.length > 0 && (
              <div className="rail-section no-print">
                <div className="rail-title">
                  <span>Speakers</span>
                  <button
                    type="button"
                    className="linkish"
                    aria-expanded={showManageSpeakers}
                    onClick={() => setShowManageSpeakers((v) => !v)}
                  >
                    {showManageSpeakers ? "Hide" : "Edit"}
                  </button>
                </div>
                {showManageSpeakers && (
                  <form className="speakers" onSubmit={handleSaveSpeakers}>
                    <p className="help" style={{ margin: "0 0 4px" }}>
                      {call.rep_speaker
                        ? "Rename speakers or change who the rep is."
                        : "Who is the rep? (Guessed: whoever spoke first.)"}
                    </p>
                    {speakers.map((orig, i) => (
                      <div key={orig} className="spk-row">
                        <input
                          type="text"
                          id={`spk-name-${i}`}
                          aria-label={`Name for ${orig}`}
                          maxLength={40}
                          value={speakerNames[orig] ?? orig}
                          onChange={(e) =>
                            setSpeakerNames((prev) => ({
                              ...prev,
                              [orig]: e.target.value,
                            }))
                          }
                        />
                        <label>
                          <input
                            type="radio"
                            name="rep"
                            value={orig}
                            checked={repSpeaker === orig}
                            onChange={() => setRepSpeaker(orig)}
                          />
                          Rep
                        </label>
                      </div>
                    ))}
                    <div className="row-actions">
                      <button className="btn" type="submit" disabled={spkBusy}>
                        Save and re-analyze
                      </button>
                      <span className={spkMsg.isError ? "msg error" : "msg"} role="status">
                        {spkMsg.text}
                      </span>
                    </div>
                  </form>
                )}
              </div>
            )}
          </aside>

        </div>
        </>
      )}

      {call.status === "done" && <CoachingActions key={call.id} call={call} />}
      <ConfirmDialog state={confirmState} onClose={() => setConfirmState(null)} />
    </>
  );
}
