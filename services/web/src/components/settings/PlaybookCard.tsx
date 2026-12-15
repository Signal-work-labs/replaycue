import { useEffect, useState, type FormEvent } from "react";
import { api } from "../../api/endpoints";
import { useAuth } from "../../context/AuthContext";
import type { PlaybookCriterionConfig, PlaybookEvaluation, PlaybookSettings, StagePlaybookSettings } from "../../types/api";

type DraftCriterion = Omit<PlaybookCriterionConfig, "weight"> & { weight: string };

function keyForNewCriterion(): string {
  return `criterion-${crypto.randomUUID().slice(0, 8)}`;
}

function starterCriteria(): DraftCriterion[] {
  return [
    { key: "problem-discovery", label: "Uncovered the core problem", guidance: "Did the rep ask focused questions that clarified the buyer's main problem and its impact? Cite the buyer's answer or the rep's question.", weight: "40" },
    { key: "buying-process", label: "Explored the buying process", guidance: "Did the rep identify who is involved in the decision and what steps remain? Use explicit statements from the call.", weight: "30" },
    { key: "next-step", label: "Agreed on a next step", guidance: "Was a specific follow-up action agreed by both sides, with an owner or time when available? Cite the agreement.", weight: "30" },
  ];
}

function asDraft(playbook: PlaybookSettings): DraftCriterion[] {
  return playbook.criteria.map((criterion) => ({ ...criterion, weight: String(criterion.weight) }));
}

export function PlaybookCard() {
  const { me, handleAuthError } = useAuth();
  const [saved, setSaved] = useState<PlaybookSettings | null>(null);
  const [stagePlaybooks, setStagePlaybooks] = useState<StagePlaybookSettings[]>([]);
  const [dealStages, setDealStages] = useState<string[]>([]);
  const [scope, setScope] = useState("");
  const [name, setName] = useState("Sales discovery");
  const [criteria, setCriteria] = useState<DraftCriterion[]>(starterCriteria);
  const [busy, setBusy] = useState(false);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [calls, setCalls] = useState<{ id: string; label: string }[]>([]);
  const [selectedCallId, setSelectedCallId] = useState("");
  const [preview, setPreview] = useState<PlaybookEvaluation | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    Promise.all([api.getPlaybook(), api.getStagePlaybooks(), api.listDeals(), api.listCalls({ status: "done", limit: 50 })]).then(([result, stages, deals, recentCalls]) => {
      if (!active) return;
      setSaved(result);
      setStagePlaybooks(stages);
      setDealStages([...new Set(deals.map((deal) => deal.stage?.trim()).filter((stage): stage is string => Boolean(stage)))].sort());
      if (result) {
        setName(result.name);
        setCriteria(asDraft(result));
      }
      const options = recentCalls.map((call) => ({ id: call.id, label: call.external_id || `Call ${call.id.slice(0, 8)}` }));
      setCalls(options);
      setSelectedCallId(options[0]?.id ?? "");
      setLoaded(true);
    }).catch((err) => {
      if (active && !handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not load the playbook.");
    });
    return () => { active = false; };
  }, [handleAuthError]);

  const selectedStage = scope || null;
  const activeSaved = selectedStage
    ? stagePlaybooks.find((playbook) => playbook.stage.toLocaleLowerCase() === selectedStage.toLocaleLowerCase()) ?? null
    : saved;

  function selectScope(value: string) {
    setScope(value);
    const next = value
      ? stagePlaybooks.find((playbook) => playbook.stage.toLocaleLowerCase() === value.toLocaleLowerCase())
      : saved;
    setName(next?.name ?? (value ? `${value} sales` : "Sales discovery"));
    setCriteria(next ? asDraft(next) : starterCriteria());
    setMessage("");
    setError("");
    setPreview(null);
  }

  const total = criteria.reduce((sum, criterion) => sum + (Number(criterion.weight) || 0), 0);
  const uniqueKeys = new Set(criteria.map(({ key }) => key)).size === criteria.length;
  const valid = name.trim().length > 0 && criteria.length > 0 && criteria.length <= 12 && uniqueKeys
    && total === 100 && criteria.every((criterion) => criterion.label.trim().length > 0
      && criterion.guidance.trim().length >= 10 && /^\d+$/.test(criterion.weight)
      && Number(criterion.weight) >= 1 && Number(criterion.weight) <= 100);
  const changed = !activeSaved || activeSaved.name !== name.trim() || JSON.stringify(asDraft(activeSaved)) !== JSON.stringify(criteria);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!valid || !changed || busy || !me?.admin) return;
    setBusy(true);
    setError("");
    setMessage("");
    setPreview(null);
    setPreviewError("");
    try {
      const payload = {
        name: name.trim(),
        criteria: criteria.map((criterion) => ({ ...criterion, label: criterion.label.trim(), guidance: criterion.guidance.trim(), weight: Number(criterion.weight) })),
      };
      const updated = selectedStage
        ? await api.updateStagePlaybook({ ...payload, stage: selectedStage })
        : await api.updatePlaybook(payload);
      if (selectedStage) {
        const stageUpdated = updated as StagePlaybookSettings;
        setStagePlaybooks((current) => [...current.filter((item) => item.stage.toLocaleLowerCase() !== selectedStage.toLocaleLowerCase()), stageUpdated]);
      }
      else setSaved(updated);
      setName(updated.name);
      setCriteria(asDraft(updated));
      setMessage(`Published ${selectedStage ? `${selectedStage} stage` : "workspace"} version ${updated.version}. Existing calls keep their current result until they are re-analyzed.`);
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not publish the playbook.");
    } finally {
      setBusy(false);
    }
  }

  async function runPreview() {
    if (!selectedCallId || !valid || previewBusy || !me?.admin) return;
    setPreviewBusy(true);
    setPreviewError("");
    setPreview(null);
    try {
      const result = await api.previewPlaybook({
        call_id: selectedCallId,
        name: name.trim(),
        criteria: criteria.map((criterion) => ({ ...criterion, label: criterion.label.trim(), guidance: criterion.guidance.trim(), weight: Number(criterion.weight) })),
      });
      setPreview(result.playbook);
    } catch (err) {
      if (!handleAuthError(err)) setPreviewError(err instanceof Error ? err.message : "Could not preview the playbook.");
    } finally {
      setPreviewBusy(false);
    }
  }

  async function remove() {
    if (!activeSaved || busy || !me?.admin || !window.confirm("Disable this playbook? Existing call results will be kept.")) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      if (selectedStage) {
        await api.deleteStagePlaybook(selectedStage);
        setStagePlaybooks((current) => current.filter((item) => item.stage.toLocaleLowerCase() !== selectedStage.toLocaleLowerCase()));
      } else setSaved(null);
      setName(selectedStage ? `${selectedStage} sales` : "Sales discovery");
      setCriteria(starterCriteria());
      setMessage("Playbook disabled. Existing call results are unchanged; future analysis will use the workspace playbook when available.");
    } catch (err) {
      if (!handleAuthError(err)) setError(err instanceof Error ? err.message : "Could not disable the playbook.");
    } finally {
      setBusy(false);
    }
  }

  function updateCriterion(index: number, patch: Partial<DraftCriterion>) {
    setCriteria((current) => current.map((criterion, i) => i === index ? { ...criterion, ...patch } : criterion));
    setMessage("");
    setError("");
    setPreview(null);
  }

  if (!loaded && !error) return <section className="panel"><p className="meta" role="status">Loading team playbook…</p></section>;

  return (
    <section className="panel playbook-card" aria-labelledby="playbook-title">
      <div className="playbook-heading">
        <div>
          <h2 id="playbook-title">Team playbook</h2>
          <p className="help">Score each call against your team's sales method. The configured model evaluates the guidance and cites transcript lines.</p>
        </div>
        {activeSaved && <span className="status st-done">Version {activeSaved.version}</span>}
      </div>
      <label htmlFor="playbook-scope">Applies to</label>
      <select id="playbook-scope" value={scope} disabled={busy} onChange={(event) => selectScope(event.target.value)}>
        <option value="">All calls (workspace default)</option>
        {[...new Set([...dealStages, ...stagePlaybooks.map((item) => item.stage)])].map((stage) => <option value={stage} key={stage}>Deal stage: {stage}</option>)}
      </select>
      <p className="help">A stage playbook overrides the workspace default for calls linked to a deal at that stage. New stage assignments are available for stages present on your deals.</p>
      <p className="help">A workspace analysis model is required for automatic scoring. Calls are still analyzed when no model is configured; the playbook result will show as not evaluated.</p>
      {me?.admin ? (
        <form onSubmit={(event) => void save(event)}>
          <label htmlFor="playbook-name">Playbook name</label>
          <input id="playbook-name" value={name} maxLength={80} disabled={busy} onChange={(event) => { setName(event.target.value); setMessage(""); setPreview(null); }} />
          <div className="playbook-criteria">
            {criteria.map((criterion, index) => (
              <fieldset className="playbook-criterion" key={criterion.key}>
                <legend>Criterion {index + 1}</legend>
                <div className="playbook-criterion-head">
                  <label>
                    Criterion name
                    <input value={criterion.label} maxLength={80} required disabled={busy} onChange={(event) => updateCriterion(index, { label: event.target.value })} />
                  </label>
                  <label>
                    Weight
                    <input type="number" min="1" max="100" step="1" value={criterion.weight} required disabled={busy} onChange={(event) => updateCriterion(index, { weight: event.target.value })} />
                  </label>
                </div>
                <label>
                  Scoring guidance
                  <textarea value={criterion.guidance} minLength={10} maxLength={700} required disabled={busy} rows={3} onChange={(event) => updateCriterion(index, { guidance: event.target.value })} />
                </label>
                <button className="btn ghost" type="button" disabled={busy || criteria.length <= 1} onClick={() => {
                  setCriteria((current) => current.filter((_, i) => i !== index));
                  setMessage("");
                }}>Remove criterion</button>
              </fieldset>
            ))}
          </div>
          <div className="playbook-total" aria-live="polite">
            <span>Total weight <strong>{total} / 100</strong></span>
            <span className="meta">Each criterion is scored as met, partly met, not met, or not applicable.</span>
          </div>
          <div className="row-actions">
            <button className="btn" type="button" disabled={busy || criteria.length >= 12} onClick={() => {
              setCriteria((current) => [...current, { key: keyForNewCriterion(), label: "New criterion", guidance: "Describe the observable behavior and what transcript evidence should support the rating.", weight: "1" }]);
              setMessage("");
            }}>Add criterion</button>
          <button className="btn primary" type="submit" disabled={busy || !valid || !changed}>{busy ? "Saving…" : activeSaved ? "Publish new version" : "Publish playbook"}</button>
            {activeSaved && <button className="btn" type="button" disabled={busy} onClick={() => void remove()}>Disable playbook</button>}
          </div>
          <section className="playbook-preview" aria-label="Preview playbook">
            <h3>Preview on a recent call</h3>
            <p className="help">Preview uses the current draft and does not change the call or publish this playbook.</p>
            <div className="row-actions">
              <select aria-label="Call to preview" value={selectedCallId} disabled={!calls.length || previewBusy} onChange={(event) => { setSelectedCallId(event.target.value); setPreview(null); }}>
                {calls.length ? calls.map((call) => <option value={call.id} key={call.id}>{call.label}</option>) : <option value="">No finished calls available</option>}
              </select>
              <button className="btn" type="button" disabled={!selectedCallId || !valid || previewBusy} onClick={() => void runPreview()}>{previewBusy ? "Evaluating…" : "Preview draft"}</button>
            </div>
            {previewError && <p className="msg error" role="alert">{previewError}</p>}
            {preview && <div className="playbook-preview-result" role="status">
              {preview.status === "not_evaluated" ? <p>{preview.reason}</p> : <>
                <strong>Preview score: {preview.score ?? "Not applicable"}{preview.score !== null && preview.score !== undefined ? "/100" : ""}</strong>
                {preview.rubric?.map((criterion) => <article key={criterion.key}>
                  <strong>{criterion.label} · {criterion.rating?.replaceAll("_", " ") ?? "not evaluated"}</strong>
                  <p>{criterion.explanation}</p>
                  {criterion.evidence.map((evidence) => <blockquote key={evidence.segment_id}>[{fmtPreviewTime(evidence.start_s)}] {evidence.speaker}: “{evidence.quote}”</blockquote>)}
                </article>)}
              </>}
            </div>}
          </section>
        </form>
      ) : activeSaved ? (
        <div className="playbook-readonly">
          <h3>{activeSaved.name}</h3>
          <p className="meta">Current version {activeSaved.version} · Workspace admins manage this playbook.</p>
          <ul>{activeSaved.criteria.map((criterion) => <li key={criterion.key}><strong>{criterion.label}</strong> · {criterion.weight} pts<p>{criterion.guidance}</p></li>)}</ul>
        </div>
      ) : <p className="meta">No playbook is active for {selectedStage ? `the ${selectedStage} stage` : "this workspace"}. A workspace admin can create one here.</p>}
      {message && <p className="msg" role="status">{message}</p>}
      {error && <p className="msg error" role="alert">{error}</p>}
    </section>
  );
}

function fmtPreviewTime(seconds: number): string {
  const total = Math.floor(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}
