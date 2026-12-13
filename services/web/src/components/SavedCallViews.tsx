import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api/endpoints";
import type { CallStatus, SharedSavedView } from "../types/api";
import { ConfirmDialog, type ConfirmState } from "./ConfirmDialog";

export interface CallFilters {
  query: string;
  status: CallStatus | "";
  meaning: boolean;
  source: string;
  rep: string;
  fromDate: string;
  toDate: string;
  severity: "" | "high" | "medium" | "low" | "info";
  tracker: string;
}

interface PersonalView extends CallFilters {
  name: string;
}

type SelectedView = {
  key: string;
  name: string;
  filters: CallFilters;
  scope: "personal" | "workspace";
};

function readViews(key: string): PersonalView[] {
  const data: unknown = JSON.parse(localStorage.getItem(key) ?? "[]");
  if (!Array.isArray(data)) return [];
  return data.flatMap((item): PersonalView[] => {
    if (!item || typeof item.name !== "string" || typeof item.query !== "string" ||
        typeof item.meaning !== "boolean" || !["", "done", "queued", "processing", "failed"].includes(item.status)) {
      return [];
    }
    const severity = ["", "high", "medium", "low", "info"].includes(item.severity) ? item.severity : "";
    return [{
      name: item.name, query: item.query, meaning: item.meaning, status: item.status as CallStatus | "",
      source: typeof item.source === "string" ? item.source : "",
      rep: typeof item.rep === "string" ? item.rep : "",
      fromDate: typeof item.fromDate === "string" ? item.fromDate : "",
      toDate: typeof item.toDate === "string" ? item.toDate : "",
      severity: severity as CallFilters["severity"], tracker: typeof item.tracker === "string" ? item.tracker : "",
    }];
  });
}

function selectedViewFilters(view: SharedSavedView): CallFilters {
  return {
    query: view.filters.query,
    status: view.filters.status,
    meaning: view.filters.meaning,
    source: view.filters.source,
    rep: view.filters.rep,
    fromDate: view.filters.fromDate,
    toDate: view.filters.toDate,
    severity: view.filters.severity,
    tracker: view.filters.tracker,
  };
}

export function SavedCallViews({ storageKey, filters, canSearchMeaning, canManageShared, onApply, onAuthError }: {
  storageKey: string;
  filters: CallFilters;
  canSearchMeaning: boolean;
  canManageShared: boolean;
  onApply: (filters: CallFilters) => void;
  onAuthError: (error: unknown) => boolean;
}) {
  const [personalViews, setPersonalViews] = useState(() => {
    try {
      return readViews(storageKey);
    } catch {
      return [];
    }
  });
  const [sharedViews, setSharedViews] = useState<SharedSavedView[]>([]);
  const [sharedLoadError, setSharedLoadError] = useState("");
  const [name, setName] = useState("");
  const [scope, setScope] = useState<"personal" | "workspace">("personal");
  const [selectedKey, setSelectedKey] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);

  useEffect(() => {
    let active = true;
    api.sharedSavedViews().then((views) => {
      if (active) {
        setSharedViews(views);
        setSharedLoadError("");
      }
    }).catch((err) => {
      if (!active || onAuthError(err)) return;
      setSharedLoadError("Workspace views could not be loaded.");
    });
    return () => { active = false; };
  }, [onAuthError]);

  const personal = personalViews.map((item) => ({
    key: `personal:${item.name}`, name: item.name, filters: item, scope: "personal" as const,
  }));
  const workspace = sharedViews.map((item) => ({
    key: `workspace:${item.id}`, name: item.name, filters: selectedViewFilters(item), scope: "workspace" as const,
  }));
  const views: SelectedView[] = [...personal, ...workspace];
  const view = views.find((item) => item.key === selectedKey);
  const canSave = Boolean(filters.query.trim() || filters.status || filters.source.trim() || filters.rep.trim() ||
    filters.fromDate || filters.toDate || filters.severity || filters.tracker);
  const meaningHasUnsupportedFilters = Boolean(view?.filters.meaning && (view.filters.status || view.filters.source ||
    view.filters.rep || view.filters.fromDate || view.filters.toDate || view.filters.severity || view.filters.tracker));

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const title = name.trim();
    if (!title || !canSave || saving) return;
    setSaving(true);
    setError("");
    try {
      if (scope === "workspace") {
        const created = await api.createSharedSavedView({ name: title, filters });
        setSharedViews((items) => [...items, created].sort((a, b) => a.name.localeCompare(b.name)));
        setSelectedKey(`workspace:${created.id}`);
      } else {
        const current = readViews(storageKey);
        if (current.some((item) => item.name.toLowerCase() === title.toLowerCase())) {
          setError("A personal view already uses that name.");
          return;
        }
        const next = [...current, { ...filters, query: filters.query.trim(), name: title }];
        localStorage.setItem(storageKey, JSON.stringify(next));
        setPersonalViews(next);
        setSelectedKey(`personal:${title}`);
      }
      setName("");
    } catch (err) {
      if (!onAuthError(err)) {
        setError(err instanceof Error ? err.message : "Could not save the view.");
      }
    } finally {
      setSaving(false);
    }
  }

  async function remove(selected: SelectedView) {
    try {
      if (selected.scope === "workspace") {
        const id = selected.key.slice("workspace:".length);
        await api.deleteSharedSavedView(id);
        setSharedViews((items) => items.filter((item) => item.id !== id));
      } else {
        const next = readViews(storageKey).filter((item) => item.name !== selected.name);
        localStorage.setItem(storageKey, JSON.stringify(next));
        setPersonalViews(next);
      }
      setSelectedKey("");
      setError("");
    } catch (err) {
      if (!onAuthError(err)) {
        setError(err instanceof Error ? err.message : "Could not remove the view.");
      }
    }
  }

  return (
    <details className="saved-call-views">
      <summary>Saved views{views.length > 0 && ` (${views.length})`}</summary>
      <p className="meta">Personal views stay in this browser. Workspace views are shared with your team.</p>
      {sharedLoadError && <p className="meta" role="status">{sharedLoadError}</p>}
      {views.length > 0 && (
        <div className="saved-view-controls">
          <select aria-label="Saved call view" value={selectedKey} onChange={(event) => {
            setSelectedKey(event.target.value);
            setError("");
          }}>
            <option value="">Choose a view</option>
            {personal.length > 0 && <optgroup label="Personal">{personal.map((item) =>
              <option key={item.key} value={item.key}>{item.name}</option>)}</optgroup>}
            {workspace.length > 0 && <optgroup label="Workspace">{workspace.map((item) =>
              <option key={item.key} value={item.key}>{item.name}</option>)}</optgroup>}
          </select>
          <button className="btn" type="button"
            disabled={!view || (view.filters.meaning && !canSearchMeaning) || meaningHasUnsupportedFilters}
            onClick={() => view && onApply(view.filters)}>
            Apply view
          </button>
          <button className="btn" type="button"
            disabled={!view || (view.scope === "workspace" && !canManageShared)}
            onClick={() => {
              if (!view) return;
              setConfirm({
                title: "Remove saved view?",
                message: view.scope === "workspace"
                  ? `Remove “${view.name}” from this workspace?`
                  : `Remove “${view.name}” from this browser?`,
                confirmLabel: "Remove view",
                danger: true,
                onConfirm: () => remove(view),
              });
            }}>Remove view</button>
        </div>
      )}
      {view?.filters.meaning && !canSearchMeaning && <p className="meta">Meaning search is currently unavailable for this workspace.</p>}
      {meaningHasUnsupportedFilters && <p className="meta">This view combines Meaning search with call filters. Apply it in Words mode.</p>}
      <form className="saved-view-controls" onSubmit={(event) => void save(event)}>
        <input type="text" aria-label="New view name" placeholder="New view name" value={name}
          maxLength={80} onChange={(event) => {
            setName(event.target.value);
            setError("");
          }} />
        {canManageShared && (
          <select aria-label="Save view to" value={scope} onChange={(event) => setScope(event.target.value as typeof scope)}>
            <option value="personal">Personal</option>
            <option value="workspace">Workspace</option>
          </select>
        )}
        <button className="btn" type="submit" disabled={!name.trim() || !canSave || saving}>
          {saving ? "Saving…" : "Save current filters"}
        </button>
      </form>
      {!canSave && <p className="meta">Add a search or filter before saving a view.</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <ConfirmDialog state={confirm} onClose={() => setConfirm(null)} />
    </details>
  );
}
