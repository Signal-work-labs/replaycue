import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/endpoints";
import { ChartCard } from "../components/ChartCard";
import { Chip } from "../components/Chip";
import { HorizontalBars } from "../components/HorizontalBars";
import { WeeklyColumns } from "../components/WeeklyColumns";
import { useAuth } from "../context/AuthContext";
import type { TrendsResponse } from "../types/api";
import { fmtShortMonthDay, fmtTime, shortId } from "../utils/format";

const KIND_LABEL: Record<string, string> = {
  pricing_objection: "Pricing objection",
  timing_objection: "Timing objection",
  authority_objection: "Needs someone else's approval",
  need_objection: "Questions the need",
  competitor_mention: "Competitor mentioned",
  no_next_step: "No next step",
  talk_ratio: "Rep talked too much",
  sentiment_shift: "Sentiment shift",
};

export function TrendsPage() {
  const { handleAuthError } = useAuth();
  const [days, setDays] = useState(30);
  const [data, setData] = useState<TrendsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .trends(days)
      .then((res) => {
        if (active) {
          setData(res);
          setError(null);
        }
      })
      .catch((err) => {
        if (active && !handleAuthError(err)) {
          setError(err instanceof Error ? err.message : "Failed to load trends");
        }
      });
    return () => {
      active = false;
    };
  }, [days, handleAuthError]);

  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="meta">Loading…</p>;

  const n = data.totals.calls;
  const pct = (v: number) => (n ? `${Math.round((100 * v) / n)}%` : "–");
  const kinds = data.kinds.filter((k) => KIND_LABEL[k.kind]);

  return (
    <>
      <div className="page-head">
        <div className="page-title"><h1>Coaching &amp; call trends</h1><p>Explore recurring topics, coaching scores and calls that need attention.</p></div>
        <span className="count">{`finished calls, last ${data.days} days`}</span>
        <span className="spacer" />
        <div className="seg-ctl" role="group" aria-label="Period">
          {[7, 30, 90].map((d) => (
            <button key={d} type="button" aria-pressed={d === days} onClick={() => setDays(d)}>
              {`${d} days`}
            </button>
          ))}
        </div>
      </div>

      <div className="tiles">
        <div className="panel tile">
          <div className="num">{String(n)}</div>
          <div className="lbl">calls analyzed</div>
        </div>
        <div className="panel tile">
          <div className="num">{data.totals.avg_score == null ? "–" : String(data.totals.avg_score)}</div>
          <div className="lbl">average call score</div>
        </div>
        <div className="panel tile">
          <div className="num">{pct(data.totals.calls_without_next_step)}</div>
          <div className="lbl">{`ended without a next step (${data.totals.calls_without_next_step})`}</div>
        </div>
        <div className="panel tile">
          <div className="num">{pct(data.totals.calls_with_high)}</div>
          <div className="lbl">{`had a high-severity flag (${data.totals.calls_with_high})`}</div>
        </div>
      </div>

      <div className="charts">
        <ChartCard
          title="What came up"
          subtitle="calls with each issue"
          rows={kinds}
          columns={[
            { header: "Issue", render: (r) => KIND_LABEL[r.kind] },
            { header: "Calls", render: (r) => r.calls },
            { header: "Share", render: (r) => pct(r.calls) },
          ]}
        >
          <HorizontalBars rows={kinds} getLabel={(r) => KIND_LABEL[r.kind]} getValue={(r) => r.calls} total={n} />
        </ChartCard>

        <ChartCard
          title="Competitors mentioned"
          subtitle="calls naming each"
          rows={data.competitors}
          columns={[
            { header: "Competitor", render: (r) => r.name },
            { header: "Calls", render: (r) => r.calls },
          ]}
        >
          <HorizontalBars
            rows={data.competitors}
            getLabel={(r) => r.name}
            getValue={(r) => r.calls}
            total={n}
            barColor="var(--bar-rose)"
          />
        </ChartCard>

        {data.trackers.length > 0 && (
          <ChartCard
            title="Trackers"
            subtitle="calls mentioning each"
            rows={data.trackers}
            columns={[
              { header: "Tracker", render: (r) => r.name },
              { header: "Calls", render: (r) => r.calls },
              { header: "Mentions", render: (r) => r.mentions },
            ]}
          >
            <HorizontalBars
              rows={data.trackers}
              getLabel={(r) => r.name}
              getValue={(r) => r.calls}
              total={n}
              barColor="var(--bar-amber)"
            />
          </ChartCard>
        )}

        <section className="panel" aria-label="Reps">
          <div className="chart-head">
            <h2>Reps</h2>
            <span className="meta">averages per call, best score first</span>
          </div>
          {data.reps.length ? (
            <div className="table-wrapper" role="region" tabIndex={0} aria-label="Reps table">
              <table>
                <thead>
                  <tr>
                    <th>Rep</th>
                    <th>Score</th>
                    <th>Talk</th>
                    <th>Longest turn</th>
                    <th>Qs</th>
                  </tr>
                </thead>
                <tbody>
                  {data.reps.map((r) => (
                    <tr key={r.rep}>
                      <td>
                        {r.rep}
                        <span className="sub">{`${r.calls} call${r.calls === 1 ? "" : "s"}`}</span>
                      </td>
                      <td>{String(r.score)}</td>
                      <td>{`${Math.round(r.talk_share * 100)}%`}</td>
                      <td>{fmtTime(r.longest_monologue_s)}</td>
                      <td>{String(r.questions)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="empty">
              No scored calls in this period. Calls added before scoring need a re-analysis (Settings).
            </p>
          )}
        </section>

        <ChartCard
          title="Calls per week"
          subtitle="hover a week for detail"
          rows={data.weekly}
          columns={[
            { header: "Week of", render: (r) => r.week },
            { header: "Calls", render: (r) => r.calls },
            { header: "With a high flag", render: (r) => r.calls_with_high },
          ]}
        >
          <WeeklyColumns rows={data.weekly} />
        </ChartCard>

        <section className="panel" aria-label="Needs attention">
          <div className="chart-head">
            <h2>Needs attention</h2>
            <span className="meta">most flags first</span>
          </div>
          {data.needs_attention.length ? (
            <div className="table-wrapper" role="region" tabIndex={0} aria-label="Calls needing attention">
              <table>
                <tbody>
                  {data.needs_attention.map((r) => (
                    <tr key={r.id}>
                      <td>
                        <Link to={`/calls/${encodeURIComponent(r.id)}`}>{r.external_id || shortId(r.id)}</Link>
                      </td>
                      <td>
                        {r.high_count > 0 && <Chip severity="high">{`${r.high_count} high`}</Chip>}
                        {r.medium_count > 0 && <Chip severity="medium">{`${r.medium_count} med`}</Chip>}
                      </td>
                      <td className="meta" style={{ whiteSpace: "nowrap" }}>
                        {fmtShortMonthDay(r.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="empty">Nothing flagged in this period.</p>
          )}
        </section>
      </div>
    </>
  );
}
