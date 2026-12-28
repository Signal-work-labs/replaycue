import { useState, type MouseEvent } from "react";

const sample = [
  { time: "08:14", speaker: "Buyer", quote: "Our security team needs the SOC 2 report before procurement can approve this.", kind: "Security objection", action: "Confirm the current report with the security team and send the approved copy." },
  { time: "12:48", speaker: "Rep", quote: "I'll send the pricing breakdown tomorrow, including the annual option.", kind: "Rep commitment", action: "Send the agreed pricing breakdown by tomorrow." },
  { time: "17:02", speaker: "Buyer", quote: "Let's wait until we've reviewed those documents before setting another meeting.", kind: "Next step not agreed", action: "Ask for a review date and confirm who owns the next step." },
];


function scrollToSection(event: MouseEvent<HTMLAnchorElement>, id: string) {
  // HashRouter owns the URL fragment, so scroll without changing the route.
  event.preventDefault();
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const section = document.getElementById(id);
  section?.focus({ preventScroll: true });
  section?.scrollIntoView({ behavior: reduceMotion ? "instant" : "smooth", block: "start" });
}

// These are captures of the real workspace rendered locally with a fictional
// pasted transcript and mocked API responses. No recordings, real accounts,
// live workspace data, or automatic speaker identification were used.
const chapters = [
  {
    title: "Find the call that needs you.",
    copy: "Bring recordings and transcripts into one searchable call library. See which reviews need attention.",
    image: "/images/replaycue-demo-library.jpg",
    height: 530,
    alt: "Call library with three fictional calls, their processing status and flagged findings",
    caption: "Call library",
  },
  {
    title: "Go back to the exact words.",
    copy: "Move from an objection or commitment to its timestamp and transcript evidence. Keep the context in view.",
    image: "/images/replaycue-demo-review.jpg",
    height: 775,
    alt: "Fictional call review connecting a pricing objection at 07:42 to the corresponding transcript text",
    caption: "Transcript and evidence",
  },
  {
    title: "Turn a moment into a next step.",
    copy: "Assign a review, set a follow-up date, and connect a practice task to the conversation.",
    image: "/images/replaycue-demo-inbox.jpg",
    height: 720,
    alt: "Review inbox with a fictional renewal assigned for follow-up and a coaching task linked to a transcript",
    caption: "Review inbox and coaching actions",
  },
];

export function LandingPage() {
  const [selected, setSelected] = useState(0);
  const moment = sample[selected];
  return (
    <div className="landing-page">
      <nav className="landing-nav" aria-label="Product">
        <a href="#features" onClick={(event) => scrollToSection(event, "features")}>Features</a>
        <a href="#self-hosted" onClick={(event) => scrollToSection(event, "self-hosted")}>Self-hosted</a>
        <a href="https://github.com/Signal-work-labs/replaycue">GitHub</a>
        <a className="landing-nav-signin" href="#/signin">Sign in</a>
      </nav>

      <section className="landing-hero" aria-labelledby="landing-title">
        <div className="landing-hero-copy">
          <h1 id="landing-title">Every call.<br /> <em>More context.</em></h1>
          <p className="landing-lede">
            Open-source sales call intelligence. Find objections, review transcript evidence, and coach
            your team on infrastructure you control.
          </p>
          <div className="landing-actions">
            <a className="landing-primary" href="#/signin">Sign in to your workspace</a>
            <a className="landing-secondary" href="https://github.com/Signal-work-labs/replaycue">GitHub project</a>
          </div>
          <p className="landing-access-note">For invited workspaces. English-only recordings preserve timestamps and explicitly mark unclear audio; Hindi and mixed-language audio require a supplied transcript. automatic speaker labels are unavailable. Speaker-specific coaching requires supplied speaker labels.</p>
        </div>

        <figure className="landing-signal">
          <div className="landing-signal-header">
            <div><strong>Crestview renewal</strong><span>Fictional transcript excerpt</span></div>
            <span className="landing-time">08:40</span>
          </div>
          <svg className="landing-timeline" viewBox="0 0 440 60" role="img" aria-label="Sample timeline showing a pricing concern at seven minutes and forty-two seconds">
            <path d="M8 28H432" stroke="currentColor" strokeOpacity=".19" strokeWidth="2" strokeLinecap="round"/>
            <path d="M8 28H384" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className="landing-timeline-played"/>
            <path d="M8 21v14 M53 23v10 M96 23v10 M138 23v10 M181 23v10 M223 23v10 M266 23v10 M308 23v10 M351 23v10 M432 21v14" stroke="currentColor" strokeOpacity=".52"/>
            <path d="M384 6v45" stroke="currentColor" strokeWidth="2"/>
            <circle cx="384" cy="28" r="7" fill="var(--landing-paper)" stroke="currentColor" strokeWidth="2"/>
            <circle cx="404" cy="28" r="3" fill="currentColor"/>
            <text x="8" y="52">00:00</text>
            <text x="374" y="9" textAnchor="end" className="landing-timeline-marker">07:42</text>
            <text x="432" y="52" textAnchor="end">08:40</text>
          </svg>
          <div className="landing-excerpt">
            <p><time>07:28</time><span>How does the proposed annual plan fit your budget?</span></p>
            <p className="landing-highlight"><time>07:42</time><span><strong>Pricing concern</strong>We need to see the monthly option before committing to an annual plan.</span></p>
            <p><time>08:05</time><span>I’ll send both pricing options tomorrow.</span></p>
          </div>
          <figcaption>One finding, linked to the conversation that created it.</figcaption>
        </figure>

        <a className="landing-scroll-cue" href="#features" onClick={(event) => scrollToSection(event, "features")}>
          <span>Follow a sample review</span>
          <svg width="16" height="22" viewBox="0 0 16 22" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
            <path d="M8 1v18M2 13l6 6 6-6" />
          </svg>
        </a>
      </section>

      <section className="landing-story" id="features" tabIndex={-1} aria-labelledby="features-title">
        <header className="landing-story-heading">
          <h2 id="features-title">From conversation<br /> to follow-through.</h2>
          <p>Explore a fictional call from the library to its next action. The examples use supplied speaker labels.</p>
        </header>
        {chapters.map((chapter, index) => (
          <article className="landing-chapter" key={chapter.caption}>
            <div className="landing-chapter-copy">
              <span className="landing-chapter-index" aria-hidden="true">{String(index + 1).padStart(2, "0")}</span>
              <h3>{chapter.title}</h3>
              <p>{chapter.copy}</p>
            </div>
            <figure className="landing-demo">
              <a className="landing-demo-image" href={chapter.image} aria-label={`Open full-size fictional ${chapter.caption.toLowerCase()} screenshot`}>
                <img src={chapter.image} alt={chapter.alt} width="1224" height={chapter.height} loading="lazy" decoding="async" />
              </a>
              <figcaption><span>{chapter.caption}</span><span>Fictional workspace · full-size preview</span></figcaption>
            </figure>
          </article>
        ))}
      </section>

      <details className="landing-demo-disclosure">
        <summary>Try a fictional evidence review</summary>
        <section className="landing-interactive-demo" aria-labelledby="demo-title">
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
      </details>

      <section className="landing-selfhosted" id="self-hosted" tabIndex={-1} aria-labelledby="selfhosted-title">
        <div>
          <h2 id="selfhosted-title">Your calls.<br />Your infrastructure.</h2>
          <p>Self-host ReplayCue and choose your analysis models. Keep control of where your recordings and transcripts live.</p>
          <a href="https://github.com/Signal-work-labs/replaycue/blob/main/docs/deployment.md">Read the deployment guide</a>
        </div>
        <div className="landing-code-card" aria-label="ReplayCue deployment">
          <p>Start locally</p>
          <code>docker compose up --build -d</code>
          <p>Load the demo calls</p>
          <code>docker compose exec api python -m callsight.admin demo</code>
        </div>
      </section>

      <footer className="landing-footer">
        <span>ReplayCue · Open-source sales call intelligence</span>
        <div><a href="https://signalworklabs.dev/products/replaycue/">Product overview</a><a href="https://github.com/Signal-work-labs/replaycue">GitHub</a><a href="#/signin">Workspace sign in</a></div>
      </footer>
    </div>
  );
}
