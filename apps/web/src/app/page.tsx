import Link from "next/link";

import ApiStatus from "@/app/components/api-status";

const stages = ["Inspect", "Diagnose", "Plan", "Review", "Test", "Verify"];

export default function Home() {
  return (
    <main className="app-shell">
      <header className="topbar">
        <Link aria-label="PatchPilot home" className="brand" href="/">
          <span aria-hidden="true" className="brand-mark">
            P
          </span>
          <span>PatchPilot</span>
        </Link>
        <nav aria-label="Main navigation" className="topnav">
          <a href="#workflow">How it works</a>
          <a href="#proof">Proof Card</a>
        </nav>
        <div className="topbar-actions">
          <ApiStatus />
          <a className="button button-small" href="#workspace">
            Start a repair <span aria-hidden="true">↗</span>
          </a>
        </div>
      </header>

      <section aria-labelledby="hero-title" className="hero">
        <div className="hero-copy">
          <p className="eyebrow">
            <span className="eyebrow-line" /> EVIDENCE-DRIVEN SOFTWARE REPAIR
          </p>
          <h1 id="hero-title">
            AI can suggest a fix.
            <br />
            <span>PatchPilot makes it</span>
            <br />
            <span className="accent">earn “verified.”</span>
          </h1>
          <p className="hero-description">
            Diagnose a bug, review a minimal patch, run isolated tests, and
            inspect the evidence behind every repair.
          </p>
          <div className="hero-actions">
            <a className="button" href="#workspace">
              Start a repair <span aria-hidden="true">→</span>
            </a>
            <a className="text-link" href="#proof">
              Explore the proof report <span aria-hidden="true">↘</span>
            </a>
          </div>
          <div className="trust-note">
            <span aria-hidden="true" className="trust-icon">
              ✓
            </span>
            <span>Nothing is applied without your approval.</span>
          </div>
        </div>

        <aside
          aria-label="Illustrative Proof Card preview, not a live run"
          className="proof-preview"
          id="proof"
        >
          <div className="card-topline">
            <span className="card-kicker">
              <span className="record-dot" /> PROOF CARD PREVIEW
            </span>
            <span className="sample-label">SAMPLE · NOT A LIVE RUN</span>
          </div>
          <div className="verdict-row">
            <div>
              <p className="field-label">REPAIR VERDICT</p>
              <h2>
                <span className="verdict-check" aria-hidden="true">
                  ✓
                </span>{" "}
                VERIFIED
              </h2>
            </div>
            <span className="policy-tag">POLICY 1.0</span>
          </div>
          <p className="card-caption">
            Illustrative example — no project has been tested.
          </p>
          <div className="test-list">
            <div className="test-row">
              <span className="test-state">PASS</span>
              <span>Targeted test</span>
              <span className="test-detail">after patch</span>
            </div>
            <div className="test-row">
              <span className="test-state">PASS</span>
              <span>Regression suite</span>
              <span className="test-detail">after patch</span>
            </div>
            <div className="test-row">
              <span className="test-state test-state-muted">BASELINE</span>
              <span>Original failure</span>
              <span className="test-detail">reproduced</span>
            </div>
          </div>
          <div className="manifest">
            <div className="manifest-heading">
              <span>EVIDENCE MANIFEST</span>
              <span className="manifest-count">SHA-256</span>
            </div>
            <div className="hash-row">
              <span>snapshot</span>
              <code>8a91…c2f0</code>
            </div>
            <div className="hash-row">
              <span>patch</span>
              <code>7b3d…e184</code>
            </div>
            <div className="hash-row">
              <span>test logs</span>
              <code>3f6c…a209</code>
            </div>
          </div>
          <p className="preview-disclaimer">
            Example values only · not evidence from an actual run
          </p>
        </aside>
      </section>

      <section aria-label="Repair stages" className="stage-strip">
        <div className="stage-label">THE REPAIR LOOP</div>
        <ol>
          {stages.map((stage, index) => (
            <li key={stage}>
              <span className="stage-index">0{index + 1}</span>
              <span>{stage}</span>
              {index < stages.length - 1 && (
                <span aria-hidden="true" className="stage-arrow">
                  →
                </span>
              )}
            </li>
          ))}
        </ol>
      </section>

      <section className="lower-section" id="workflow">
        <div>
          <p className="eyebrow">BUILT FOR TRUST, NOT JUST SUGGESTIONS</p>
          <h2>
            Every repair leaves
            <br />
            an evidence trail.
          </h2>
        </div>
        <div className="principle-grid">
          <article>
            <span className="principle-index">01</span>
            <h3>You stay in control</h3>
            <p>
              Inspect and approve the proposed patch before it touches the
              workspace copy.
            </p>
          </article>
          <article>
            <span className="principle-index">02</span>
            <h3>Tests run isolated</h3>
            <p>
              Approved checks belong in a disposable sandbox, not the API
              process.
            </p>
          </article>
          <article>
            <span className="principle-index">03</span>
            <h3>Verdicts need evidence</h3>
            <p>
              The backend computes status from captured results; a model cannot
              declare success.
            </p>
          </article>
        </div>
      </section>

      <section className="workspace-cta" id="workspace">
        <div>
          <p className="eyebrow">READY WHEN YOU ARE</p>
          <h2>
            Start with the bug.
            <br />
            <span>Finish with the proof.</span>
          </h2>
        </div>
        <button className="button button-disabled" disabled type="button">
          Workspace setup is coming next <span aria-hidden="true">↗</span>
        </button>
      </section>

      <footer className="footer">
        <Link
          aria-label="PatchPilot home"
          className="brand footer-brand"
          href="/"
        >
          <span aria-hidden="true" className="brand-mark">
            P
          </span>
          <span>PatchPilot</span>
        </Link>
        <span>Fix the bug. Prove the fix. Show the evidence.</span>
        <span>Hackathon prototype · Not a substitute for review or CI</span>
      </footer>
    </main>
  );
}
