import { useEffect, useId, useRef, useState } from "react";

const findings = [
  { label: "Pricing objection", time: "00:18", speaker: "Sam", quote: "At that price we're above the budget I can approve this quarter.", context: "The buyer says the price is above their approval limit. It is not a rejection of the product." },
  { label: "Rep commitment", time: "00:31", speaker: "Maya", quote: "I'll send you the itemized breakdown tomorrow.", context: "The rep commits to sending a breakdown, with a time attached." },
  { label: "Next step not agreed", time: "00:50", speaker: "Sam", quote: "Not yet. I need to see the breakdown first.", context: "Thursday was suggested, but the buyer did not accept the meeting." },
] as const;

export function FirstCallGuide({ onChoose }: { onChoose: (mode: "paste" | "upload") => void }) {
  const [showSample, setShowSample] = useState(false);
  const [finding, setFinding] = useState(0);
  const title = useId();
  const sampleId = useId();
  const sampleHeading = useRef<HTMLHeadingElement>(null);
  const sampleButton = useRef<HTMLButtonElement>(null);
  const evidence = findings[finding];

  useEffect(() => {
    if (showSample) sampleHeading.current?.focus();
  }, [showSample]);

  return (
    <section aria-labelledby={title} className="panel first-call-guide">
      <div className="first-call-kicker">GET STARTED · FIRST REVIEW</div>
      <h2 id={title}>Review your first call</h2>
      <p>Start with a sample or bring a call you have permission to review. See each finding beside the exact words that support it.</p>
      <div className="first-call-choices">
        <button ref={sampleButton} type="button" className="btn primary" aria-expanded={showSample} aria-controls={sampleId}
          onClick={() => setShowSample(!showSample)}>{showSample ? "Hide sample review" : "Try a sample review"}</button>
        <button className="btn" type="button" onClick={() => onChoose("paste")}>Paste a transcript</button>
        <button className="btn" type="button" onClick={() => onChoose("upload")}>Upload a recording</button>
      </div>
      <div className="first-call-sample" id={sampleId} hidden={!showSample}>
        <h3 tabIndex={-1} ref={sampleHeading}>Sample review: a budget objection</h3>
        <p>This fictional call is for practice. Nothing is saved to your workspace or counted in your stats.</p>
        <div className="first-call-evidence">
          <div className="first-call-findings" role="group" aria-label="Sample findings">
            {findings.map((item, index) => (
              <button type="button" className="btn" key={item.time} aria-pressed={index === finding} onClick={() => setFinding(index)}>
                <span className="first-call-time">{item.time}</span> {item.label}
              </button>
            ))}
          </div>
          <div className="first-call-quote" aria-live="polite" aria-atomic="true">
            <p className="first-call-speaker"><span className="first-call-time">{evidence.time}</span> · {evidence.speaker}</p>
            <blockquote>“{evidence.quote}”</blockquote>
            <p>{evidence.context}</p>
          </div>
        </div>
        <button className="btn" type="button" onClick={() => { setShowSample(false); sampleButton.current?.focus(); }}>Close sample</button>
      </div>
    </section>
  );
}
