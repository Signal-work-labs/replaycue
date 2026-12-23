import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/endpoints";
import { Chip } from "../components/Chip";
import { useAuth } from "../context/AuthContext";
import type { AuditEntry } from "../types/api";
import { fmtDate, formatActor, shortId } from "../utils/format";

function AuditTarget({ entry }: { entry: AuditEntry }) {
  if (!entry.target) return <span className="meta">–</span>;
  if (!(entry.action.startsWith("call.") || entry.action.startsWith("recording."))) {
    return <>{entry.target}</>;
  }
  if (entry.action === "call.delete") {
    return <span className="meta">{`${shortId(entry.target)} (deleted)`}</span>;
  }
  return (
    <Link className="mono" to={`/calls/${encodeURIComponent(entry.target)}`}>
      {shortId(entry.target)}
    </Link>
  );
}

export function AuditPage() {
  const { handleAuthError } = useAuth();
  const [rows, setRows] = useState<AuditEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .auditLog(200)
      .then((list) => {
        if (active) {
          setRows(list);
          setError(null);
        }
      })
      .catch((err) => {
        if (active && !handleAuthError(err)) {
          setError(err instanceof Error ? err.message : "Failed to load audit log");
        }
      });
    return () => {
      active = false;
    };
  }, [handleAuthError]);

  if (error) return <p className="error">{error}</p>;
  if (!rows) return <p className="meta">Loading…</p>;

  return (
    <>
      <div className="page-head">
        <div className="page-title"><h1>Workspace audit log</h1><p>Review recorded access and changes in your workspace.</p></div>
        <span className="count">{rows.length} events</span>
      </div>
      <section className="panel">
        {rows.length ? (
          <div className="table-wrapper" role="region" tabIndex={0} aria-label="Audit log">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Who</th>
                  <th>Action</th>
                  <th>Call / target</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={`${r.at}-${r.action}-${i}`}>
                    <td className="meta">{fmtDate(r.at)}</td>
                    <td>
                      <Chip severity={r.actor.startsWith("webhook:") ? "medium" : "info"}>
                        {formatActor(r.actor)}
                      </Chip>
                    </td>
                    <td>
                      <code>{r.action}</code>
                    </td>
                    <td>
                      <AuditTarget entry={r} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="empty">Nothing recorded yet.</p>
        )}
      </section>
    </>
  );
}
