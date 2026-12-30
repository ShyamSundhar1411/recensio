// The Roadmap page's board: a track of the phases, a summary, and one card per phase with its
// items, all from lib/roadmap.json, which scripts/roadmap.mjs writes from ROADMAP.md before each
// build. Nothing is decided here beyond layout: statuses, items and order come from that file.
import Link from 'next/link';
import data from '@/lib/roadmap.json';
import './roadmap.css';

type Status = 'shipped' | 'in progress' | 'next' | 'planned';
type Item = { name: string; text: string; done: boolean };
type Phase = { number: number; title: string; goal: string; status: string; design: string; items: Item[] };

const phases = data.phases as Phase[];
const inbox = data.inbox as string[];

const LABEL: Record<Status, string> = {
  shipped: 'Shipped',
  'in progress': 'In progress',
  next: 'Up next',
  planned: 'Planned',
};
const statusOf = (p: Phase) => p.status as Status;
const cls = (s: Status) => `is-${s.replace(' ', '-')}`;
const anchor = (p: Phase) => `phase-${p.number}`;

function Check({ done }: { done: boolean }) {
  return (
    <span className={`rm-check${done ? ' is-done' : ''}`} aria-hidden>
      {done ? (
        <svg viewBox="0 0 12 12" width="10" height="10">
          <path d="M2.5 6.2 5 8.6l4.5-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      ) : null}
    </span>
  );
}

function Track() {
  return (
    <ol className="rm-track" aria-label="Phases" style={{ ['--rm-stops' as string]: phases.length }}>
      {phases.map((p) => {
        const s = statusOf(p);
        return (
          <li key={p.number} className={`rm-stop ${cls(s)}`}>
            <a href={`#${anchor(p)}`} className="rm-stop-link">
              <span className="rm-node" aria-hidden>
                {s === 'shipped' ? (
                  <svg viewBox="0 0 12 12" width="12" height="12">
                    <path d="M2.5 6.2 5 8.6l4.5-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                ) : (
                  p.number
                )}
              </span>
              <span className="rm-stop-text">
                <span className="rm-stop-phase">Phase {p.number}</span>
                <span className="rm-stop-title">{p.title}</span>
                <span className="rm-stop-status">{LABEL[s]}</span>
              </span>
            </a>
          </li>
        );
      })}
    </ol>
  );
}

function Summary() {
  const items = phases.flatMap((p) => p.items);
  const done = items.filter((i) => i.done).length;
  const current =
    phases.find((p) => p.status === 'in progress') ?? phases.find((p) => p.status === 'next') ?? phases[0];
  return (
    <dl className="rm-summary">
      <div>
        <dt>Phases</dt>
        <dd>{phases.length}</dd>
      </div>
      <div>
        <dt>Items</dt>
        <dd>{items.length}</dd>
      </div>
      <div>
        <dt>Shipped</dt>
        <dd>
          {done}
          <span className="rm-summary-of"> of {items.length}</span>
        </dd>
      </div>
      <div className="rm-summary-now">
        <dt>{current.status === 'in progress' ? 'Now' : 'Up next'}</dt>
        <dd>
          <a href={`#${anchor(current)}`}>
            Phase {current.number} · {current.title}
          </a>
        </dd>
      </div>
    </dl>
  );
}

function PhaseCard({ phase }: { phase: Phase }) {
  const s = statusOf(phase);
  const done = phase.items.filter((i) => i.done).length;
  const share = phase.items.length ? (done / phase.items.length) * 100 : 0;
  return (
    <article id={anchor(phase)} className={`rm-card ${cls(s)}`} aria-labelledby={`${anchor(phase)}-title`}>
      <header className="rm-card-head">
        <span className="rm-eyebrow">Phase {phase.number}</span>
        <span className={`rm-pill ${cls(s)}`}>{LABEL[s]}</span>
      </header>
      <h3 id={`${anchor(phase)}-title`} className="rm-card-title">
        {phase.title}
      </h3>
      <p className="rm-goal">{phase.goal}</p>
      <div
        className="rm-progress"
        role="progressbar"
        aria-label={`Phase ${phase.number} items shipped`}
        aria-valuemin={0}
        aria-valuemax={phase.items.length}
        aria-valuenow={done}
      >
        <span style={{ width: `${share}%` }} />
      </div>
      <p className="rm-progress-label">
        {done} of {phase.items.length} shipped
      </p>
      <ul className="rm-items">
        {phase.items.map((item) => (
          <li key={item.name} className={item.done ? 'is-done' : undefined}>
            <Check done={item.done} />
            <div>
              <p className="rm-item-name">{item.name}</p>
              <p className="rm-item-text">{item.text}</p>
            </div>
          </li>
        ))}
      </ul>
      <footer className="rm-card-foot">
        <Link href={phase.design}>Read the design →</Link>
      </footer>
    </article>
  );
}

/** The Roadmap page's entry point: `<!-- roadmap:board -->` in docs/roadmap.md becomes this. */
export function RoadmapBoard() {
  return (
    <div className="rm not-prose">
      <Track />
      <Summary />
      <div className="rm-legend" aria-hidden>
        {(['shipped', 'in progress', 'next', 'planned'] as Status[]).map((s) => (
          <span key={s}>
            <span className={`rm-dot ${cls(s)}`} />
            {LABEL[s]}
          </span>
        ))}
      </div>
      <div className="rm-grid">
        {phases.map((p) => (
          <PhaseCard key={p.number} phase={p} />
        ))}
      </div>
      <section className="rm-inbox" aria-labelledby="rm-inbox-title">
        <h3 id="rm-inbox-title" className="rm-card-title">
          Ideas inbox
        </h3>
        {inbox.length ? (
          <ul>
            {inbox.map((idea) => (
              <li key={idea}>{idea}</li>
            ))}
          </ul>
        ) : (
          <p className="rm-goal">Empty for now. New ideas land here before they are placed in a phase.</p>
        )}
      </section>
    </div>
  );
}
