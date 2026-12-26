import { useState } from "react";
import { Link } from "react-router-dom";
import "../styles/landing.css";

const sample = [
  { time: "08:14", speaker: "Buyer", quote: "Our security team needs the SOC 2 report before procurement can approve this.", kind: "Security objection", action: "Confirm the current report with the security team and send the approved copy." },
  { time: "12:48", speaker: "Rep", quote: "I'll send the pricing breakdown tomorrow, including the annual option.", kind: "Rep commitment", action: "Send the agreed pricing breakdown by tomorrow." },
  { time: "17:02", speaker: "Buyer", quote: "Let's wait until we've reviewed those documents before setting another meeting.", kind: "Next step not agreed", action: "Ask for a review date and confirm who owns the next step." },
];
const workflow = [
  { title: "Upload or paste", detail: "Bring a recording or a transcript you have permission to review." },
  { title: "Track processing", detail: "Follow the import status and recover failed deliveries." },
  { title: "Review evidence", detail: "Jump to the exact timestamp behind a finding." },
  { title: "Assign coaching", detail: "Link practice tasks to the call moment, with an owner and due date." },
];

export function LandingPage() {
  const [selected, setSelected] = useState(0);
  const moment = sample[selected];
  return (
    <div className="landing-page">
      <section className="landing-hero" aria-labelledby="landing-title">
        <div className="landing-hero-copy">
          <h1 id="landing-title">Turn sales calls into grounded coaching actions.</h1>
          <p className="landing-lede">Upload a recording or paste a transcript, track processing, review timestamped evidence, and assign clear coaching actions with owners and due dates.</p>
          <div className="landing-actions">
            <button type="button" className="btn primary" onClick={() => {
              setSelected(0);
              document.getElementById("sample-first-moment")?.focus();
            }}>Try fictional first-call demo</button>
            <Link className="btn" to="/signin">Sign in to your workspace</Link>
          </div>
          <p className="landing-access-note">Open-source, self-hostable call intelligence. Access is currently by invitation.</p>
        </div>
        <section className="landing-demo" aria-labelledby="demo-title">
          <header><div><strong id="demo-title">First-call demo</strong><small>Fictional conversation with supplied speaker labels · no account required</small></div><span className="landing-demo-ready">Sample</span></header>
          <div className="landing-demo-content">
            <p className="landing-demo-instruction">Select a moment to see the evidence-linked coaching action.</p>
            <div className="landing-moments" role="group" aria-label="Fictional transcript moments">
              {sample.map((item, i) => (
                <button key={item.time} id={i === 0 ? "sample-first-moment" : undefined} type="button"
                  aria-pressed={i === selected} onClick={() => setSelected(i)}>
                  <span className="landing-moment-head"><strong>{item.speaker}</strong><time>{item.time}</time></span>
                  <span>“{item.quote}”</span>
                </button>
              ))}
            </div>
            <div className="landing-demo-action" aria-live="polite" aria-atomic="true">
              <span>{moment.kind} · {moment.time}</span>
              <strong>{moment.action}</strong>
              <small>Illustrative coaching action. Nothing is saved or sent.</small>
            </div>
          </div>
        </section>
      </section>

      <section id="workflow" className="landing-workflow" aria-labelledby="workflow-title">
        <h2 id="workflow-title">A simple first-call workflow</h2>
        <p>From your call to the next useful coaching conversation.</p>
        <ol>
          {workflow.map((step, i) => <li key={step.title}><span className="landing-step-num">{String(i + 1).padStart(2, "0")}</span><div><h3>{step.title}</h3><p>{step.detail}</p></div></li>)}
        </ol>
      </section>
      <section id="evidence" className="landing-evidence" aria-labelledby="evidence-title">
        <div>
          <h2 id="evidence-title">See the words behind the insight.</h2>
          <p>Review recordings with timestamped transcripts, then inspect exact evidence. Speaker-specific scores and commitments require a transcript with supplied speaker labels.</p>
          <Link to="/signin" className="btn primary">Review a call</Link>
        </div>
        <figure className="landing-preview">
          <img src="/images/replaycue-call.png" width="1440" height="960" alt="ReplayCue call review showing an objection beside transcript evidence" loading="lazy" />
          <figcaption>ReplayCue call review · fictional example</figcaption>
        </figure>
      </section>
      <section id="governance" className="landing-governance" aria-labelledby="governance-title">
        <div><h2 id="governance-title">Your calls. Your workspace.</h2><p>Built for teams that want to keep control of call data and review responsibilities.</p></div>
        <div className="landing-governance-grid">
          <article><h3>Workspace separation</h3><p>Invited members access their workspace. Platform administration is a separate role.</p></article>
          <article><h3>Accountable access</h3><p>Review workspace access and audit events with the appropriate permissions.</p></article>
          <article><h3>Self-hosted by design</h3><p>Run ReplayCue on infrastructure you control and configure your analysis models.</p><a href="https://github.com/Signal-work-labs/replaycue/blob/main/docs/deployment.md">Deployment guide →</a></article>
        </div>
      </section>
      <footer className="landing-footer"><span>ReplayCue · Open-source sales call intelligence</span><div><a href="https://signalworklabs.dev/products/replaycue/">Signalwork Labs</a><a href="https://github.com/Signal-work-labs/replaycue">GitHub</a><Link to="/signin">Sign in</Link></div></footer>
    </div>
  );
}
