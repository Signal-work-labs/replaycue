import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/endpoints";
import { Chip } from "../components/Chip";
import { useAuth } from "../context/AuthContext";
import type { DealSummary } from "../types/api";
import { fmtMediumDate, money } from "../utils/format";

function RisksCell({ risks }: { risks: string[] }) {
  if (!risks.length) return <span className="meta">None</span>;
  return (
    <ul className="risks">
      {risks.map((r, i) => (
        <li key={i}>{r}</li>
      ))}
    </ul>
  );
}

export function DealsPage() {
  const { handleAuthError } = useAuth();
  const navigate = useNavigate();

  const [deals, setDeals] = useState<DealSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [amount, setAmount] = useState("");
  const [msg, setMsg] = useState<{ text: string; isError: boolean }>({ text: "", isError: false });

  const load = useCallback(async () => {
    try {
      const list = await api.listDeals();
      setDeals(list);
      setError(null);
    } catch (err) {
      if (!handleAuthError(err)) {
        setError(err instanceof Error ? err.message : "Failed to load deals");
      }
    }
  }, [handleAuthError]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = amount.trim();
    const parsed = trimmed ? Number(trimmed.replace(/[, ]/g, "")) : null;
    if (parsed !== null && !(parsed >= 0)) {
      setMsg({ text: "Amount must be a number.", isError: true });
      return;
    }
    try {
      const d = await api.createDeal({ name, amount: parsed });
      navigate(`/deals/${encodeURIComponent(d.id)}`);
    } catch (err) {
      if (!handleAuthError(err)) {
        setMsg({ text: err instanceof Error ? err.message : "Failed to create deal", isError: true });
      }
    }
  };

  if (error) return <p className="error">{error}</p>;
  if (!deals) return <p className="meta">Loading…</p>;

  const atRisk = deals.filter((d) => d.risks.length && d.calls).length;

  return (
    <>
      <div className="page-head">
        <div className="page-title"><h1>Deals</h1><p>Link conversations to opportunities and review the latest risks.</p></div>
        <span className="count">
          {`${deals.length} deal${deals.length === 1 ? "" : "s"}${atRisk ? `, ${atRisk} with warnings` : ""}`}
        </span>
      </div>
      <section className="panel">
        {deals.length ? (
          <div className="table-wrapper" role="region" tabIndex={0} aria-label="Deals table">
            <table>
              <thead>
                <tr>
                  <th>Deal</th>
                  <th className="hide-sm">Stage</th>
                  <th>Amount</th>
                  <th>Calls</th>
                  <th>Last call</th>
                  <th className="hide-sm">Avg score</th>
                  <th>Warnings</th>
                </tr>
              </thead>
              <tbody>
                {deals.map((d) => (
                  <tr key={d.id} className="clickable" onClick={() => navigate(`/deals/${encodeURIComponent(d.id)}`)}>
                    <td>
                      <Link className="callname" to={`/deals/${encodeURIComponent(d.id)}`} onClick={(e) => e.stopPropagation()}>
                        {d.name}
                      </Link>
                      {d.source !== "manual" && <span className="sub">{d.source}</span>}
                    </td>
                    <td className="hide-sm">
                      {d.stage ? <Chip severity="info">{d.stage}</Chip> : <span className="meta">–</span>}
                    </td>
                    <td className="mono">{money(d.amount)}</td>
                    <td className="mono">{d.calls}</td>
                    <td style={{ whiteSpace: "nowrap" }}>{fmtMediumDate(d.last_call_at)}</td>
                    <td className="hide-sm mono">{d.avg_score == null ? "–" : String(d.avg_score)}</td>
                    <td>
                      <RisksCell risks={d.risks} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="empty">No deals yet. Add one below, or connect HubSpot in Settings and sync.</p>
        )}

        <h2 style={{ marginTop: 18 }}>New deal</h2>
        <form className="row-actions" onSubmit={handleSubmit}>
          <label htmlFor="deal-name" className="sr-only">
            Deal name
          </label>
          <input
            type="text"
            id="deal-name"
            maxLength={200}
            required
            placeholder="Acme expansion"
            value={name}
            onChange={(e) => setName(e.target.value)}
            style={{ maxWidth: 260 }}
          />
          <label htmlFor="deal-amount" className="sr-only">
            Amount
          </label>
          <input
            type="text"
            id="deal-amount"
            inputMode="decimal"
            placeholder="12000"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            style={{ maxWidth: 140 }}
          />
          <button className="btn primary" type="submit">
            Add deal
          </button>
          <span className={msg.isError ? "msg error" : "msg"} role="status">
            {msg.text}
          </span>
        </form>
        <p className="help">Link calls to a deal from each call's page.</p>
      </section>
    </>
  );
}
