import { Link } from "react-router-dom";
import type { MouseEvent } from "react";
import "../styles/landing.css";

function scrollToSection(event: MouseEvent<HTMLAnchorElement>, id: string) {
  event.preventDefault();
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

const features = [
  {
    number: "01",
    title: "Find the moments that matter",
    copy: "Surface pricing and timing objections, competitor mentions, commitments, and calls that end without a next step.",
  },
  {
    number: "02",
    title: "See the evidence behind every insight",
    copy: "Jump from a finding to the speaker, timestamp, and transcript line it came from. Review the call in context.",
  },
  {
    number: "03",
    title: "Coach with a consistent scorecard",
    copy: "Review calls, assign follow-ups, leave comments, and spot coaching patterns across your team.",
  },
  {
    number: "04",
    title: "Keep control of your data",
    copy: "Run ReplayCue on your own infrastructure, choose your analysis models, and keep recordings where you need them.",
  },
];

export function LandingPage() {
  return (
    <div className="landing-page">
      <nav className="landing-nav" aria-label="Product">
        <a href="#features" onClick={(event) => scrollToSection(event, "features")}>Features</a>
        <a href="#self-hosted" onClick={(event) => scrollToSection(event, "self-hosted")}>Self-hosted</a>
        <a href="https://github.com/Signal-work-labs/replaycue">GitHub</a>
        <Link className="landing-nav-signin" to="/signin">Sign in <span aria-hidden="true">↗</span></Link>
      </nav>

      <section className="landing-hero" aria-labelledby="landing-title">
        <div className="landing-hero-copy">
          <p className="landing-eyebrow"><span /> Open-source call intelligence</p>
          <h1 id="landing-title">Sales call insights, <em>on your terms.</em></h1>
          <p className="landing-lede">
            Review calls, find coaching opportunities, and trace every insight back to the transcript.
            Run ReplayCue on infrastructure you control.
          </p>
          <div className="landing-actions">
            <Link className="landing-primary" to="/signin">Sign in to your workspace <span aria-hidden="true">→</span></Link>
            <a className="landing-secondary" href="https://github.com/Signal-work-labs/replaycue">Explore the open-source project</a>
          </div>
          <p className="landing-access-note">ReplayCue is currently available to invited workspaces.</p>
        </div>

        <figure className="landing-preview">
          <img
            src="/images/replaycue-call.png"
            alt="ReplayCue call review showing an objection beside its highlighted transcript evidence"
            width="1440"
            height="960"
          />
          <figcaption><span className="landing-live-dot" /> Findings stay connected to the words behind them</figcaption>
        </figure>
      </section>

      <section className="landing-proof" id="features" aria-label="ReplayCue capabilities">
        <div><strong>Evidence-linked</strong><span>Review the transcript behind each finding</span></div>
        <div><strong>Team-ready</strong><span>Reviews, scorecards, and coaching follow-ups</span></div>
        <div><strong>Self-hosted</strong><span>Choose where your call data lives</span></div>
      </section>

      <section className="landing-features" aria-labelledby="features-title">
        <div className="landing-section-heading">
          <p className="landing-eyebrow">From conversation to coaching</p>
          <h2 id="features-title">Make every call easier to review.</h2>
          <p>Give your team a clear path from what happened on a call to what to do next.</p>
        </div>
        <div className="landing-feature-grid">
          {features.map((feature) => (
            <article className="landing-feature" key={feature.number}>
              <span className="landing-feature-number">{feature.number}</span>
              <h3>{feature.title}</h3>
              <p>{feature.copy}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="landing-selfhosted" id="self-hosted" aria-labelledby="selfhosted-title">
        <div>
          <p className="landing-eyebrow">Built for control</p>
          <h2 id="selfhosted-title">Your calls. Your infrastructure.</h2>
          <p>
            ReplayCue is open-source software for teams that want useful call analysis without
            handing their recordings to another hosted platform. Run it yourself and configure
            the analysis models that suit your needs.
          </p>
          <a href="https://github.com/Signal-work-labs/replaycue/blob/main/docs/deployment.md">Read the deployment guide <span aria-hidden="true">→</span></a>
        </div>
        <div className="landing-code-card" aria-label="ReplayCue deployment">
          <div className="landing-code-top"><span /><span /><span /> <small>YOUR INFRASTRUCTURE</small></div>
          <div className="landing-code-body">
            <span className="landing-code-muted"># Start your workspace</span>
            <code>docker compose up --build -d</code>
            <span className="landing-code-muted"># Load the demo calls</span>
            <code>docker compose exec api python -m callsight.admin demo</code>
            <span className="landing-code-success">✓ &nbsp;Ready for your first review</span>
          </div>
        </div>
      </section>

      <footer className="landing-footer">
        <span>ReplayCue <span aria-hidden="true">·</span> Open-source sales call intelligence</span>
        <div><a href="https://signalworklabs.dev/products/replaycue/">Product overview</a><a href="https://github.com/Signal-work-labs/replaycue">GitHub</a><Link to="/signin">Workspace sign in</Link></div>
      </footer>
    </div>
  );
}
