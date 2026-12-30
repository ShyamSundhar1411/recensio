import Link from 'next/link';
import type { ReactNode } from 'react';
import { highlight } from 'fumadocs-core/highlight';
import { Logo } from '@/components/logo';
import { AgentArt, FlowArt, LedgerArt } from '@/components/home/iso-art';
import { headline, pct } from '@/components/bench/figures';
import { BenchmarkExplorer } from '@/components/bench/explorer';
import bench from '@/lib/benchmarks.json';
import { AssistantDemo } from '@/components/home/assistant-demo';
import { CopyButton } from '@/components/home/copy-button';
import { CountUp } from '@/components/home/count-up';
import { LedgerDemo } from '@/components/home/ledger-demo';
import { Reveal } from '@/components/home/reveal';
import { SceneFrame } from '@/components/home/scene-frame';
import { Sky } from '@/components/home/sky';
import { SmoothScroll } from '@/components/home/smooth-scroll';
import { TimeConsole } from '@/components/home/time-console';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Metadata } from 'next';
import { pageMetadata } from '@/lib/metadata';
import { appName, pypiUrl, repoUrl, siteDescription, siteUrl, tagline } from '@/lib/shared';
import '@/components/home/home.css';

export const metadata: Metadata = pageMetadata({
  title: `${appName}: ${tagline.charAt(0).toLowerCase()}${tagline.slice(1).replace(/\.$/, '')}`,
  description: siteDescription,
  path: '/',
  type: 'website',
});

/** The released version, read from pyproject.toml at build time (the site is built from master). */
function version(): string | undefined {
  try {
    const toml = readFileSync(join(process.cwd(), '..', 'pyproject.toml'), 'utf8');
    return /^version\s*=\s*"([^"]+)"/m.exec(toml)?.[1];
  } catch {
    return undefined;
  }
}

/** Structured data for search engines: the library as source code and as an installable package. */
function JsonLd() {
  const v = version();
  const common = {
    name: appName,
    description: siteDescription,
    url: pypiUrl,
    sameAs: [`${siteUrl}/`, repoUrl],
    license: 'https://opensource.org/licenses/MIT',
    ...(v ? { version: v } : {}),
  };
  const data = {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'SoftwareSourceCode',
        ...common,
        codeRepository: repoUrl,
        programmingLanguage: { '@type': 'ComputerLanguage', name: 'Python' },
        runtimePlatform: 'Python 3.11+',
      },
      {
        '@type': 'SoftwareApplication',
        ...common,
        applicationCategory: 'DeveloperApplication',
        operatingSystem: 'Linux, macOS, Windows',
        downloadUrl: pypiUrl,
        installUrl: pypiUrl,
        ...(v ? { softwareVersion: v } : {}),
        offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
      },
    ],
  };
  return (
    <script
      type="application/ld+json"
      // JSON with "<" escaped, so the text cannot close the script element
      dangerouslySetInnerHTML={{ __html: JSON.stringify(data).replace(/</g, '\\u003c') }}
    />
  );
}

/**
 * TOPPLE SCENE: the interactive "how it works" scene, the same one docs/index.md embeds.
 * Set to undefined to hide its section.
 */
const TOPPLE_SCENE_URL: string | undefined =
  'https://topple.shyamsundhar.com/embed/#z=jVfbjts2EH3XVwz0lCDeheW9xsAW2CRF0wJt0iYo0KeAlmibWJl0Scle_33PDKmLvZttXnYtijMcnjlzZtSYptZz-uj29JcutQ3G0d75h5CFdrNR_jCnD65sN9o2gRa6dBtNinbaY6OltQmN8wdySwobVddUrpVd6XBOv9pKP-pAymuqtDc7XdHSuw2ZZkLKVqTh40D_tjo07Mlgqw177bFPBXaoqFKNPs8eTDMnteIAssar5dKUc7xfZlXrFdvO6WIWsmzlXbul4Fpf4tz8S_yRZ0TWVQjClVj97F3Vlo085WRKZ--Wptb0eDelw92024x1HFXiyvn77ufT7bNpb7B1tSkNn_s5_Xq6_RLbU5S1rlbaU95DHhfm1Kx1ugJD0Pi2WdOrnapNRY1h6IHcg3V7K4-v-9tZ54G_CZryP7qfKQLDCWkQw-zqJOjKLJeUf8DftLXk1ce7q-nJxpRu3O7vlPiVV9t1sloZ9n5z6j1RAQjKDwq6xxBZb_mgYtqflIAxiTb5PwChf3qVGDTcd6dLEE8C4h_ENOwuDNqohQpyQLxzMUT1sKL8Fw7-yMTqhkk_WFxwSGKAWMHT_E_59wbc_OY6uDY6BBBzsLq6nUYjrxtvNPJG-cfDwiN7QStfdojFhwGA3o55px8bDtG1uDyyjsdjKt0cHyWVQfk9_0sbF67ps8j7MuH-2U8DS7KB4EfLPY2PVgdyYZlJkwlz8NARI-sZgsWU-KwjgOxL6fJQEF8FAMnFjeocbeLUcBmM3kbw8W4EqGQgqUOedZ7HezJ4OnoeRzfy5HVw9Y5FSpKaDa_4Fl0qUvWttc2zbhHvBfeM4982KOUpLncP5zvAVLG8iGRC_pi4okJf18yLJdIa1eLAmtdu-RrV-SC-ZYukoKKMbdyQAybQKoowJADeOAOBo9ogEmUsKpy1oxPmhV6C3ef0CcJsHqk2VocJOduVZTWBzNBuBk9SB0Heeb1xLNS8XaSGF1VVpSW4s_UB5zhQYVmjZSDEAwoVXlKpzsXE6j3FTEet58hcHd2VtePrQLrXgK1BNOgPtWYQskw1ND2_gpdniQgM4AyiOQJx0mGes3EhxoMBFzX0j1_NTl4lKkefJaqtubum_LrHOX_OyFS15vULrIr16IDLbm1UF2PvM8qLDuEJFRHX_Miyc38px_ZOarcCvksHLs5o2y4QylpXc3pT0FkxIb1coghAM5pNZ9dn04uzaSF-j5wMhXkUFO-7xr5nivU09nFWi5TH_Bl7VF9M1M8o5u7FhAyK1h7yoWRuuWQstTZREmdtDx0drWvWALYrnO2ob8tM0W5rp5iYwn5mwdkesr7FyqJtyDG79pwy6ahqg0GC6H7J53bplOEhzSEp67RWgDYwr4X6tdeqSjHFkmG_4EGQfiJZw7MtNbNEEEqAT_i57DvfpLsQB6o3C83Jj4S_lWQ_keiE4ReETqz8k5MrC_Jvv8_3YvpDhBf_8db5s2YdJ4tYW-KiYnAwaJzcP14wgpWf2gwkjgPJfASQepqXEU-KSyZK4Iul0bBWkLsDmijTAxSKPVCFh0D7tYpKeCy1QRmWH_D2d2m9qJQrFt1O8H1rOaUG-qof0Rcn9KAPe6F6LAfRMZl6JGira1CamwI26i3LJ5RRDt8jRmPhDArMY5xlkWviMCtcjtEys0TA6WJ6VqlDFF0ZkXcFu3btag2FjlwrWw-Ym8iY4olgFFExnmmXR5K5h0q7_ST2O8FgpBbFlfgYTMdkukqK9LTZjvl0gWEPOJnUvQfDk4YsNvL6-kSiTgPfFcAyIhn93ZwEOerU0eJiCqgPnBy1YlHZFc8b9tDF-jvt7MnbJ-QkWLUNa9fE_pmijU5j_UWDWBT38hETukSOaDwrZESAfnqWa5aIGhS23FyBV-QyZFW1XHUgdf8VIpTaewf-i1smDTPGxDfBrCyPEMytJZq9EKZvE9Ay3suiCHmsuaf2TtiSqypyEyWG7fi4ILVw2M5VBk-_tVYL1buvFmDYehu5m27D4i2Bd172Bh8u8qHyDTjFaQS-mhjihEPv3PRFg0qJ7UXq6pzeQVDkM0emF1H9B71NNQA0O-C7TM6KPpNPR9uUz_cR3huOghV96J0CSgIk9v6XJgbZcDGo25Oen79T5YPMdnxUdHg5JnuqLnzByHwpx3NFTtL3XUwS5y4Zf28m6FnCue_TfjIWoNCLs-KKXo1T_jp6fmlMiBsirt-ZECAue2-aBlKImVV7FFcanq5fFqWxCl13KjT73wL_-gztounty-dxq5sMpJSDi1l_8NsfOjjyB2xNX-HyWcAT4XSMImtB9h8';

const INSTALL = 'pip install "recensio[sqlalchemy,mcp]"';
const HERO_INSTALL = 'pip install recensio';

const QUICKSTART = `from datetime import date
from recensio import Ledger, MemoryStore

ledger = Ledger(MemoryStore())

doc, _ = await ledger.create_document(
    "refund-policy", "Refund policy",
    "Refunds are accepted within 30 days.",
    effective_from=date(2025, 1, 1),
)
# a revision: only the changed line is stored
await ledger.ingest(
    doc.id,
    "Refunds are accepted within 14 days.",
    effective_from=date(2026, 3, 1),
)

# the same question, as of two dates
for as_of in (date(2026, 2, 28),
              date(2026, 3, 2)):
    hit, = await ledger.search(
        "refund window", k=1, as_of=as_of)
    print(as_of, f"v{hit.version_number}",
          hit.text)`;

const OUTPUT = `2026-02-28 v1 Refunds are accepted within 30 days.
2026-03-02 v2 Refunds are accepted within 14 days.`;

const MCP_ADD = `claude mcp add recensio -- \\
  python -m recensio.mcp \\
  --store sqlite:////path/to/kb.sqlite`;

const MCP_JSON = `{
  "mcpServers": {
    "recensio": {
      "command": "python",
      "args": [
        "-m", "recensio.mcp", "--store",
        "sqlite:////path/to/kb.sqlite"
      ]
    }
  }
}`;

const MCP_FACTS = [
  'search, resolve_document, document_history, diff_versions, what_changed, impact and attest',
  'Read-only by default; --write adds ingest, publish_ops and withdraw',
  'attest returns an evidence bundle, signed with a key you hold',
  '--scope pins a tenant; --prefix opens a store inside your app database',
];

const HOOD = [
  {
    title: 'A version ledger',
    tag: 'Bitemporal',
    body: 'Documents are split into normalised, content-addressed segments. Versions form a DAG, with branches for backdated fixes and three-way merges.',
    art: <LedgerArt />,
  },
  {
    title: 'Change sets to any index',
    tag: 'Any RAG',
    body: 'Every publish emits change sets with validity metadata. Date filters push down to Chroma, SQL, Elasticsearch or Qdrant, or Recensio wraps any retriever.',
    art: <FlowArt />,
  },
  {
    title: 'Tools for agents',
    tag: 'MCP',
    body: 'An MCP server exposes search as of a date, what changed, impact and attest as tools, read-only by default. See § 04.',
    art: <AgentArt />,
  },
];

const AUDIENCES = [
  {
    eyebrow: 'For RAG builders',
    title: 'Answer from the text that applied.',
    body: 'Keep your chunker, vector store and retriever. Recensio settles time before retrieval, so the model never reconciles old and new text.',
    points: [
      'Date filters pushed down to Chroma, SQL, Elasticsearch or Qdrant, or any retriever wrapped',
      'Exact, BM25, dense and versioned-graph channels, fused with RRF',
      'An evaluation harness with golden sets, probes and retrieval metrics',
      'An MCP server and a LangChain retriever for agents',
    ],
    code: 'await ledger.search("refund window", as_of=date(2025, 6, 1))',
    link: { text: 'Integrating with your RAG', href: '/docs/integration' },
  },
  {
    eyebrow: 'For compliance and records teams',
    title: 'Show what was known, and when.',
    body: 'Every version records when it applied and when it was learned, so a past answer can be reproduced exactly as it was given.',
    points: [
      'The text in force on any date, as it was known on any date',
      'Backdated corrections recorded with the date they were learned',
      'Evidence bundles with a sha256 digest, optionally HMAC-signed',
      'Pins that keep the versions a decision relied on',
    ],
    code: 'await ledger.resolve("refund-policy", as_of=date(2025, 6, 1), known_at=...)',
    link: { text: 'How resolution works', href: '/docs/concepts' },
  },
];

const GUARANTEES = [
  {
    title: 'History is never rewritten',
    body: 'A revision or a correction is a new version. A backdated fix records the date it was learned instead of editing the past.',
    cite: 'Concepts · two timelines',
    href: '/docs/concepts',
    icon: <path d="M3 4h10M3 8h10M3 12h6 M12.5 10.5v3 M11 12h3" />,
  },
  {
    title: 'Answers reproduce on any date',
    body: 'The same as_of and known_at resolve to the same text. Compaction archives history but never changes what resolve returns.',
    cite: 'Storage · compaction',
    href: '/docs/storage',
    icon: <path d="M13 8a5 5 0 1 1-1.5-3.6 M13 2.5v2.5h-2.5 M8 5.5V8l1.8 1.2" />,
  },
  {
    title: 'Every passage has a version',
    body: 'Each hit carries its document, the version it came from and why it was found. attest() bundles the segments an answer relied on.',
    cite: 'Retrieval · provenance',
    href: '/docs/retrieval',
    icon: <path d="M4 2.5h5l3 3v8H4z M9 2.5v3h3 M6 9h4 M6 11h2.5" />,
  },
  {
    title: 'Deterministic by default',
    body: 'The default normaliser, diff, BM25 and hashing embedder are deterministic, so tests and audits reproduce. Learned components are opt-in.',
    cite: 'Evaluating retrieval',
    href: '/docs/evaluation',
    icon: <path d="M2.5 8h3l1.5-4 2 8 1.5-4h3" />,
  },
  {
    title: 'No lock-in',
    body: 'The core depends only on pydantic. Storage, vectors, HTTP, LangChain and MCP are optional extras behind small protocols.',
    cite: 'Integrating with your RAG',
    href: '/docs/integration',
    icon: <path d="M6 10a2.5 2.5 0 0 1 0-3.5l2-2a2.5 2.5 0 0 1 3.5 3.5l-1 1 M10 6a2.5 2.5 0 0 1 0 3.5l-2 2a2.5 2.5 0 0 1-3.5-3.5l1-1" />,
  },
  {
    title: 'Yours to run',
    body: 'MIT licensed and in-process, against memory or your own SQL database. Agents get read-only tools unless you start the server with writes.',
    cite: 'MCP · security',
    href: '/docs/mcp#security',
    icon: <path d="M8 2.5 3 4.5v3.5c0 3 2.2 5 5 6 2.8-1 5-3 5-6V4.5z M6 8l1.5 1.5L10.5 6.5" />,
  },
];

const SOURCES = [
  {
    name: 'A folder',
    body: 'Markdown or text files under a path. Content hashes as revisions, so a touched file is not read again.',
    tag: 'no dependency',
    icon: <path d="M2 4.5h4l1.5 1.5H14v6.5H2z" />,
  },
  {
    name: 'Git',
    body: 'A repository replayed commit by commit. Bisect names the commit that changed an answer.',
    tag: 'the git command',
    icon: (
      <>
        <circle cx="5" cy="3.5" r="1.5" />
        <circle cx="5" cy="12.5" r="1.5" />
        <circle cx="11" cy="5" r="1.5" />
        <path d="M5 5v6 M11 6.5c0 2.5-6 2-6 4.5" />
      </>
    ),
  },
  {
    name: 'Web pages',
    body: 'Terms, SLA and pricing pages. A version only when the wording changes, never for markup or tracking ids.',
    tag: 'no dependency',
    icon: (
      <>
        <circle cx="8" cy="8" r="5.5" />
        <path d="M2.5 8h11 M8 2.5c-2.2 2.2-2.2 8.8 0 11 M8 2.5c2.2 2.2 2.2 8.8 0 11" />
      </>
    ),
  },
  {
    name: 'S3',
    body: 'Latest objects, or a versioned bucket’s whole history with delete markers. Uses the client you pass.',
    tag: 'your client',
    icon: <path d="M3 4.5c0-1 2.2-1.8 5-1.8s5 .8 5 1.8-2.2 1.8-5 1.8-5-.8-5-1.8z M3 4.5l1.2 8c.2 1 1.8 1.6 3.8 1.6s3.6-.6 3.8-1.6l1.2-8" />,
  },
  {
    name: 'Notion',
    body: 'Pages and databases. Each block keeps its id, so an edited paragraph is an edit, not a rewrite.',
    tag: 'no dependency',
    icon: <path d="M3.5 2.5h9v11h-9z M5.5 5.5h5 M5.5 8h5 M5.5 10.5h3" />,
  },
];

const SYNC_FACTS = [
  'An unchanged item is skipped without being read',
  'Edits made in the ledger survive the next sync',
  'A deleted page is retired from that day, not erased',
  'Once, every 10 minutes, or from a webhook',
];

const FACTS = [
  { n: 2, label: 'timelines on every version', note: 'when it applied, when it was learned' },
  { n: 4, label: 'retrieval channels', note: 'exact, BM25, dense and graph, fused with RRF' },
  { n: 1, label: 'core dependency', note: 'pydantic; everything else is an extra' },
  { n: 0, label: 'services needed to start', note: 'an in-memory store runs in your process' },
];

const FOOTER = [
  {
    title: 'Guides',
    links: [
      { text: 'Overview', href: '/docs' },
      { text: 'Concepts', href: '/docs/concepts' },
      { text: 'Integrating with your RAG', href: '/docs/integration' },
      { text: 'For agents', href: '/docs/agents' },
      { text: 'MCP for assistants', href: '/docs/mcp' },
    ],
  },
  {
    title: 'Reference',
    links: [
      { text: 'Retrieval', href: '/docs/retrieval' },
      { text: 'Evaluating retrieval', href: '/docs/evaluation' },
      { text: 'API reference', href: '/docs/reference/ledger' },
    ],
  },
  {
    title: 'Project',
    links: [
      { text: 'GitHub', href: repoUrl },
      { text: 'Changelog', href: `${repoUrl}/blob/master/CHANGELOG.md` },
      { text: 'License (MIT)', href: `${repoUrl}/blob/master/LICENSE` },
    ],
  },
];

async function Code({ code, lang }: { code: string; lang: string }) {
  return highlight(code, {
    lang,
    theme: 'vesper',
    components: {
      pre: ({ style: _style, ...props }) => <pre {...props} />,
    },
  });
}

function GitHubIcon() {
  return (
    <svg viewBox="0 0 16 16" className="size-4" aria-hidden fill="currentColor">
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

function Arrow() {
  return (
    <svg viewBox="0 0 16 16" className="size-3.5" aria-hidden>
      <path d="M3 8h10M9 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function Check() {
  return (
    <svg viewBox="0 0 16 16" className="mt-[3px] size-3.5 shrink-0" aria-hidden>
      <path d="M3 8.5l3 3 7-7" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** the benchmark glimpse: three numbers read from lib/benchmarks.json */
function benchTiles() {
  const [stale, lift] = headline();
  return [
    stale,
    lift,
    {
      n: pct(bench.judgeMatrix.agreement),
      label: 'agreement between the two answer judges',
      note: `Cohen's kappa ${bench.judgeMatrix.kappa.toFixed(3)} over ${bench.judgeMatrix.pairs.toLocaleString('en-US')} labelled answers; neither judge grades its own family`,
    },
  ];
}

const WRAP = 'mx-auto w-full max-w-[1188px] px-5 sm:px-6';

/** a section's mark: a numbered clause on a ruler, the hero's rail in miniature */
function Mark({ n, label, invert }: { n: string; label: string; invert?: boolean }) {
  return (
    <Reveal className={`rc-mark flex items-center gap-3 font-mono text-[11.5px] ${invert ? 'is-invert' : ''}`}>
      <span className="rc-mark-n">§ {n}</span>
      <span className="rc-mark-label">{label}</span>
      <span className="rc-mark-rule h-[9px] flex-1" aria-hidden />
    </Reveal>
  );
}

function SectionHead({
  n,
  eyebrow,
  title,
  body,
  action,
  invert,
}: {
  n: string;
  eyebrow: string;
  title: ReactNode;
  body: ReactNode;
  action?: ReactNode;
  invert?: boolean;
}) {
  return (
    <div>
      <Mark n={n} label={eyebrow} invert={invert} />
      <Reveal className="mt-8 grid gap-5 sm:mt-10 lg:grid-cols-12 lg:items-end lg:gap-8">
        <h2 className="rc-serif rc-h2 lg:col-span-7 text-[clamp(2.3rem,1.6rem+2.4vw,3.7rem)] leading-[1.02]">{title}</h2>
        <div className="lg:col-span-5 lg:col-start-8 lg:pb-1.5">
          <p className={`max-w-[34rem] text-[16.5px] leading-relaxed ${invert ? 'rc-invert-muted' : 'text-fd-muted-foreground'}`}>{body}</p>
          {action ? <div className="mt-6">{action}</div> : null}
        </div>
      </Reveal>
    </div>
  );
}

export default function HomePage() {
  return (
    <div className="flex flex-1 flex-col">
      <JsonLd />
      <SmoothScroll />

      {/* hero: the sky, the claim, and the product under it */}
      <section className="relative -mt-14">
        <div className="rc-hero-bg rc-hero-sky absolute inset-x-0 top-0 h-[min(88svh,860px)] overflow-hidden">
          <Sky variant="hero" className="absolute inset-0 size-full" />
        </div>
        <div className={`${WRAP} relative pt-[calc(3.5rem+9vh)] sm:pt-[calc(3.5rem+11vh)]`}>
          <div className="rc-hero-in grid gap-7 lg:grid-cols-12 lg:items-end lg:gap-8">
            <div className="lg:col-span-8">
              <p className="flex items-center gap-2 text-[13px] text-fd-foreground/75">
                <Logo className="size-[0.95em]" />
                Recensio · a bitemporal knowledge ledger for RAG
              </p>
              <h1 className="rc-serif rc-display mt-5 text-[clamp(3.1rem,1.6rem+5.6vw,6.6rem)] leading-[0.95] text-fd-foreground">
                Ask what was true,
                <br />
                <em className="rc-grad-text">as of any date.</em>
              </h1>
            </div>
            <div className="lg:col-span-4 lg:pb-2">
              <p className="max-w-[30rem] text-[16.5px] leading-relaxed text-fd-foreground/80 sm:text-[17px]">
                Every document keeps its full history as small changes on two timelines: when each version applied, and
                when it was learned. Retrieval answers from the text in force on the date you ask about, on top of the
                RAG you already have.
              </p>
              <div className="mt-7 flex flex-wrap items-center gap-3">
                <Link href="/docs" className="rc-pill rc-pill-dark">
                  Read the docs
                </Link>
                <a href={repoUrl} className="rc-pill rc-pill-glass">
                  <GitHubIcon />
                  GitHub
                </a>
              </div>
              <div className="rc-hero-install rc-pill-glass mt-4 inline-flex max-w-full items-center gap-3 rounded-full py-1.5 pr-1.5 pl-4 font-mono text-[13.5px]">
                <span className="truncate">
                  <span aria-hidden className="opacity-45">
                    ${' '}
                  </span>
                  {HERO_INSTALL}
                </span>
                <CopyButton
                  text={HERO_INSTALL}
                  className="grid size-8 shrink-0 place-items-center rounded-full opacity-70 transition-opacity hover:opacity-100"
                />
              </div>
            </div>
          </div>
          <div className="rc-console-in rc-tilt mt-12 sm:mt-14">
            <TimeConsole />
          </div>
          <p className="rc-caption mx-auto mt-5 max-w-[46rem] text-center text-[13.5px] leading-relaxed text-fd-muted-foreground">
            An illustration of one document with four versions. v3 corrects v2 from the same effective date but was only
            learned on 10 July; switch known_at to see the answer as it stood before that.
          </p>
        </div>
      </section>

      {/* proof: the claim, run */}
      <section className={`${WRAP} pt-24 sm:pt-36`}>
        <SectionHead
          n="01"
          eyebrow="Proof"
          title={
            <>
              One question, two dates,
              <br className="max-sm:hidden" /> <em>two answers.</em>
            </>
          }
          body="Create a document, ingest a revision, and search before and after it takes effect. This runs as written, in memory, with Python 3.11 or later."
          action={
            <Link href="/docs/integration" className="rc-pill rc-pill-line">
              Already have a vector store? <Arrow />
            </Link>
          }
        />
        <Reveal className="mt-12 grid gap-4 sm:mt-16 lg:grid-cols-12" delay={80}>
          <div className="rc-code min-w-0 overflow-hidden rounded-[18px] lg:col-span-7">
            <div className="rc-code-head flex items-center justify-between px-5 py-2 font-mono text-[11.5px]">
              quickstart.py
              <CopyButton text={QUICKSTART} className="grid size-7 place-items-center rounded-full opacity-70 hover:opacity-100" />
            </div>
            <div className="px-4 py-4 sm:px-5">
              <Code code={QUICKSTART} lang="python" />
            </div>
          </div>
          <div className="flex min-w-0 flex-col gap-4 lg:col-span-5">
            <div className="rc-code overflow-hidden rounded-[18px]">
              <div className="rc-code-head flex items-center justify-between gap-3 px-5 py-2 font-mono text-[11.5px]">
                <span>install</span>
                <span className="rc-code-note ml-auto rounded-full px-2 py-0.5 font-sans text-[11px]">on PyPI</span>
                <CopyButton text={INSTALL} className="grid size-7 place-items-center rounded-full opacity-70 hover:opacity-100" />
              </div>
              <div className="rc-code-wrap px-5 py-4">
                <Code code={INSTALL} lang="bash" />
              </div>
              <p className="rc-code-foot px-5 pb-4 text-[12.5px] leading-relaxed">
                Recensio is on PyPI. The core needs only pydantic, and the extras add SQL storage and the MCP
                server.
              </p>
            </div>
            <div className="rc-code flex-1 overflow-hidden rounded-[18px]">
              <div className="rc-code-head flex items-center justify-between px-5 py-[15px] font-mono text-[11.5px]">
                output
                <span className="flex items-center gap-1.5">
                  <span className="rc-pulse relative size-1.5 rounded-full" />
                  deterministic
                </span>
              </div>
              <div className="rc-code-wrap px-5 py-4">
                <Code code={OUTPUT} lang="text" />
              </div>
            </div>
          </div>
        </Reveal>
      </section>

      {/* the ledger, feature by feature */}
      <section className={`${WRAP} pt-28 sm:pt-40`}>
        <SectionHead
          n="02"
          eyebrow="The ledger"
          title={
            <>
              Every version,
              <br className="max-sm:hidden" /> <em>on two timelines.</em>
            </>
          }
          body="Each version records when it applies and when it was learned, and stores only the segments it changed. The agent receives one grounded, time-consistent snapshot instead of mixed versions."
          action={
            <Link href="/docs/concepts" className="rc-pill rc-pill-dark">
              How resolution works
            </Link>
          }
        />
        <Reveal className="mt-12 sm:mt-16" delay={80}>
          <LedgerDemo />
        </Reveal>
      </section>

      {/* under the hood */}
      <section className={`${WRAP} pt-28 sm:pt-40`}>
        <SectionHead
          n="03"
          eyebrow="Under the hood"
          title={
            <>
              The ledger is the
              <br className="max-sm:hidden" /> <em>source of truth.</em>
            </>
          }
          body="Keep your chunker, vector store and retriever. Their indexes are derived from the ledger and can be rebuilt from it with replay."
        />
        <div className="mt-12 grid gap-8 sm:mt-16 md:grid-cols-3 md:gap-5">
          {HOOD.map((card, i) => (
            <Reveal key={card.title} delay={i * 90} className="rc-lift">
              <div className="rc-tile overflow-hidden rounded-[22px] px-4 pb-2 pt-6">{card.art}</div>
              <div className="px-1 pt-5">
                <h3 className="flex flex-wrap items-center gap-2.5 text-[17px] font-normal tracking-tight">
                  {card.title}
                  <span className="rc-tag">{card.tag}</span>
                </h3>
                <p className="mt-2.5 text-[14.5px] leading-relaxed text-fd-muted-foreground">{card.body}</p>
              </div>
            </Reveal>
          ))}
        </div>
      </section>

      {/* sources: documents come in from where they live */}
      <section id="sources" className={`${WRAP} pt-28 sm:pt-40`}>
        <SectionHead
          n="04"
          eyebrow="Sources"
          title={
            <>
              Documents come in
              <br className="max-sm:hidden" /> <em>from where they live.</em>
            </>
          }
          body="A connector lists and fetches; one sync engine decides what each change does to the ledger, the same way for every source. Each revision becomes a version, in force from the date the source gives it."
          action={
            <Link href="/docs/sources" className="rc-pill rc-pill-dark">
              Syncing sources
            </Link>
          }
        />
        <div className="rc-guar rc-src mt-12 grid sm:mt-16 sm:grid-cols-2 lg:grid-cols-5">
          {SOURCES.map((src, i) => (
            <Reveal key={src.name} delay={i * 70} className="rc-guar-cell rc-src-cell flex flex-col px-1 py-8 sm:px-6">
              <span className="rc-guar-icon grid size-9 place-items-center rounded-xl">
                <svg viewBox="0 0 16 16" className="size-4" aria-hidden>
                  <g fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round">
                    {src.icon}
                  </g>
                </svg>
              </span>
              <h3 className="mt-5 text-[17px] tracking-tight">{src.name}</h3>
              <p className="mt-2 text-[14px] leading-relaxed text-fd-muted-foreground">{src.body}</p>
              <span className="mt-auto pt-5">
                <span className="rc-tag">{src.tag}</span>
              </span>
            </Reveal>
          ))}
        </div>
        <Reveal className="mt-10 grid gap-x-7 gap-y-3 text-[14px] text-fd-muted-foreground sm:grid-cols-2">
          {SYNC_FACTS.map((f) => (
            <span key={f} className="flex items-center gap-2">
              <span className="text-fd-foreground">
                <Check />
              </span>
              {f}
            </span>
          ))}
        </Reveal>
      </section>

      {/* MCP: the ledger in an assistant */}
      <section id="mcp" className={`${WRAP} pt-28 sm:pt-40`}>
        <SectionHead
          n="05"
          eyebrow="MCP"
          title={
            <>
              Your assistant asks,
              <br className="max-sm:hidden" /> <em>as of the date.</em>
            </>
          }
          body="Recensio ships an MCP server. Claude Code, Claude Desktop, Cursor, VS Code or any MCP client gets tools that answer from the text in force on the date in question, and cite the version they quote."
          action={
            <Link href="/docs/mcp" className="rc-pill rc-pill-dark">
              Set up the MCP server
            </Link>
          }
        />
        <div className="mt-12 grid gap-4 sm:mt-16 lg:grid-cols-12">
          <Reveal className="min-w-0 lg:col-span-7" delay={80}>
            <AssistantDemo />
          </Reveal>
          <Reveal className="rc-mcp-card flex min-w-0 flex-col gap-4 lg:col-span-5" delay={160}>
            <div className="rc-code overflow-hidden rounded-[18px]">
              <div className="rc-code-head flex items-center justify-between gap-3 px-5 py-2 font-mono text-[11.5px]">
                <span>Claude Code</span>
                <CopyButton text={MCP_ADD} className="grid size-7 place-items-center rounded-full opacity-70 hover:opacity-100" />
              </div>
              <div className="rc-code-wrap px-5 py-4">
                <Code code={MCP_ADD} lang="bash" />
              </div>
            </div>
            <div className="rc-code overflow-hidden rounded-[18px]">
              <div className="rc-code-head flex items-center justify-between gap-3 px-5 py-2 font-mono text-[11.5px]">
                <span>mcp.json · Claude Desktop, Cursor</span>
                <CopyButton text={MCP_JSON} className="grid size-7 place-items-center rounded-full opacity-70 hover:opacity-100" />
              </div>
              <div className="px-5 py-4">
                <Code code={MCP_JSON} lang="json" />
              </div>
              <p className="rc-code-foot px-5 pb-4 text-[12.5px] leading-relaxed">
                Use the Python you installed Recensio into and an absolute store path. VS Code and other clients:
                see the guide.
              </p>
            </div>
            <ul className="space-y-2.5 px-1 pt-1 text-[14px] leading-snug text-fd-muted-foreground">
              {MCP_FACTS.map((f) => (
                <li key={f} className="flex gap-2.5">
                  <span className="text-fd-foreground">
                    <Check />
                  </span>
                  {f}
                </li>
              ))}
            </ul>
          </Reveal>
        </div>
        <p className="rc-caption mx-auto mt-5 max-w-[46rem] text-center text-[13.5px] leading-relaxed text-fd-muted-foreground">
          The same policy as the console at the top: on 10 August 2025 the answer is v3, a correction to v2 that was in
          force from 1 May but only learned on 10 July.
        </p>
      </section>

      {/* who it is for: the dark band */}
      <section className="rc-ink mt-28 py-24 sm:mt-40 sm:py-32">
        <div className={WRAP}>
          <SectionHead
            n="06"
            eyebrow="Who it is for"
            invert
            title={
              <>
                Two readers of the same history,
                <br className="max-sm:hidden" /> <em>one ledger.</em>
              </>
            }
            body="The people who build retrieval and the people who answer for it ask the same question from different sides: what did the system know, and when."
          />
          <div className="mt-12 grid gap-4 sm:mt-16 md:grid-cols-2">
            {AUDIENCES.map((a, i) => (
              <Reveal key={a.eyebrow} delay={i * 110} className="rc-aud flex flex-col rounded-[22px] p-6 sm:p-9">
                <p className="rc-invert-muted text-[13px]">{a.eyebrow}</p>
                <h3 className="rc-serif mt-3 text-[30px] leading-[1.08] sm:text-[36px]">{a.title}</h3>
                <p className="rc-invert-muted mt-4 text-[15px] leading-relaxed">{a.body}</p>
                <ul className="mt-6 space-y-3 text-[14.5px] leading-snug">
                  {a.points.map((p) => (
                    <li key={p} className="flex gap-3">
                      <span className="rc-aud-check">
                        <Check />
                      </span>
                      {p}
                    </li>
                  ))}
                </ul>
                <div className="rc-aud-code mt-8 rounded-xl px-4 py-3 font-mono text-[11.5px] leading-relaxed [overflow-wrap:anywhere]">{a.code}</div>
                <Link href={a.link.href} className="rc-aud-link mt-6 inline-flex items-center gap-2 self-start text-[14px]">
                  {a.link.text} <Arrow />
                </Link>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* guarantees */}
      <section className={`${WRAP} pt-28 sm:pt-40`}>
        <SectionHead
          n="07"
          eyebrow="Guarantees"
          title={
            <>
              Properties you can check,
              <br className="max-sm:hidden" /> <em>not promises.</em>
            </>
          }
          body="Each of these is a property of the code, documented where it is enforced. Recensio is alpha software; these hold today and the tests keep them."
        />
        <div className="rc-guar mt-12 grid sm:mt-16 sm:grid-cols-2 lg:grid-cols-3">
          {GUARANTEES.map((g, i) => (
            <Reveal key={g.title} delay={(i % 3) * 80} className="rc-guar-cell flex flex-col px-1 py-8 sm:px-7">
              <span className="rc-guar-icon grid size-9 place-items-center rounded-xl">
                <svg viewBox="0 0 16 16" className="size-4" aria-hidden>
                  <g fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round">
                    {g.icon}
                  </g>
                </svg>
              </span>
              <h3 className="mt-5 text-[17px] tracking-tight">{g.title}</h3>
              <p className="mt-2 text-[14.5px] leading-relaxed text-fd-muted-foreground">{g.body}</p>
              <Link href={g.href} className="rc-cite mt-auto inline-flex items-center gap-1.5 self-start pt-5 font-mono text-[11px]">
                <span aria-hidden>↳</span> {g.cite}
              </Link>
            </Reveal>
          ))}
        </div>
      </section>

      {/* facts, counted */}
      <section className={`${WRAP} pt-20 sm:pt-28`}>
        <Reveal className="rc-facts grid grid-cols-2 lg:grid-cols-4">
          {FACTS.map((f) => (
            <div key={f.label} className="rc-fact px-1 py-7 sm:px-7">
              <CountUp value={f.n} className="rc-serif block text-[64px] leading-none tabular-nums sm:text-[84px]" />
              <p className="mt-3 text-[14.5px]">{f.label}</p>
              <p className="mt-1 text-[13px] leading-snug text-fd-muted-foreground">{f.note}</p>
            </div>
          ))}
        </Reveal>
      </section>

      {/* benchmarks: a glimpse, the full page is in the docs */}
      <section id="benchmarks" className={`${WRAP} pt-28 sm:pt-40`}>
        <SectionHead
          n="08"
          eyebrow="Benchmarks"
          title={
            <>
              Measured on seven datasets,
              <br className="max-sm:hidden" /> <em>not claimed.</em>
            </>
          }
          body={`Recensio ${bench.meta.recensio} against plain RAG, store date filters and an agent with a date-filter tool, answered by ${bench.meta.answerers.length} models and graded by cross-family judges. Run by Recensio's authors; every number has its interval, test and method on the benchmarks page.`}
          action={
            <Link href="/docs/benchmarks" className="rc-pill rc-pill-dark">
              See the full benchmarks <Arrow />
            </Link>
          }
        />
        <Reveal className="bx mt-12 sm:mt-16">
          <div className="bx-tiles">
            {benchTiles().map((t) => (
              <div key={t.label} className="bx-tile">
                <p className="rc-serif text-[52px] leading-none tabular-nums sm:text-[64px]">{t.n}</p>
                <p className="mt-3 text-[14.5px]">{t.label}</p>
                <p className="mt-1 text-[13px] leading-snug text-fd-muted-foreground">{t.note}</p>
              </div>
            ))}
          </div>
        </Reveal>
        <Reveal className="mt-14 sm:mt-16" delay={80}>
          <h3 className="text-[17px] tracking-tight">Explore the results</h3>
          <p className="mb-1 mt-1 text-[14px] text-fd-muted-foreground">
            How often retrieval hands the model a version not in force at the question&apos;s date. Switch to answer accuracy or the head-to-head;
            hover any mark for its 95% interval and n.
          </p>
          <BenchmarkExplorer compact metric="ctxStale" view="dataset" chart="bars" metrics={['ctxStale', 'rank1Stale', 'acc']} views={['dataset', 'h2h']} />
          <Link href="/docs/benchmarks" className="text-[14px] underline underline-offset-4">
            Every metric, model and chart on the benchmarks page
          </Link>
        </Reveal>
      </section>

      {/* the interactive scene, kept to one side */}
      {TOPPLE_SCENE_URL ? (
        <section className={`${WRAP} pt-28 sm:pt-40`}>
          <Mark n="09" label="Walk-through" />
          <div className="mt-8 grid gap-8 sm:mt-10 lg:grid-cols-12 lg:items-center lg:gap-10">
            <Reveal className="lg:col-span-4">
              <h2 className="rc-serif rc-h2 text-[clamp(2.1rem,1.5rem+2vw,3.1rem)] leading-[1.04]">
                Follow one document <em>through time.</em>
              </h2>
              <p className="mt-5 text-[16px] leading-relaxed text-fd-muted-foreground">
                A revised policy arrives, an unchanged copy stores nothing, a question is asked as of last year, and a
                correction is learned later. Play the scene or step through it.
              </p>
            </Reveal>
            <Reveal className="rc-scene-frame rounded-[24px] p-2 sm:p-5 lg:col-span-8" delay={80}>
              <SceneFrame src={TOPPLE_SCENE_URL} title="How Recensio works, as an interactive scene" />
            </Reveal>
          </div>
        </section>
      ) : null}

      {/* closing band */}
      <section className={`${WRAP} pb-10 pt-28 sm:pt-40`}>
        <Reveal className="rc-band-bg relative overflow-hidden rounded-[26px]">
          <Sky variant="band" className="absolute inset-0 size-full" seed={7} />
          <div className="relative flex min-h-[380px] flex-col items-center justify-center px-6 py-20 text-center sm:min-h-[460px]">
            <Logo className="rc-band-mark size-10" />
            <h2 className="rc-serif mt-6 max-w-[16ch] text-[clamp(2.3rem,1.5rem+2.8vw,3.9rem)] leading-[1.02] text-fd-foreground">
              Time is settled <em>before the agent sees anything.</em>
            </h2>
            <div className="mt-8 flex flex-wrap justify-center gap-3">
              <Link href="/docs" className="rc-pill rc-pill-dark">
                Read the docs
              </Link>
              <a href={repoUrl} className="rc-pill rc-pill-glass">
                <GitHubIcon />
                GitHub
              </a>
            </div>
          </div>
        </Reveal>
      </section>

      <footer className={`${WRAP} pb-12 pt-10`}>
        <div className="grid grid-cols-2 gap-10 border-t border-fd-border pt-10 md:grid-cols-12">
          <div className="col-span-2 md:col-span-5">
            <p className="inline-flex items-center gap-[0.42em] text-[17px] font-semibold tracking-tight">
              <Logo className="size-[0.86em] translate-y-[-0.03em]" />
              Recensio
            </p>
            <p className="mt-3 max-w-xs text-sm leading-relaxed text-fd-muted-foreground">{tagline}</p>
            <p className="mt-6 text-xs text-fd-muted-foreground">
              <i>recensio</i>: Latin for a critically revised version of a text.
            </p>
          </div>
          {FOOTER.map((col) => (
            <div key={col.title} className="md:col-span-2">
              <p className="text-[13px] text-fd-muted-foreground">{col.title}</p>
              <ul className="mt-3 space-y-2 text-sm">
                {col.links.map((link) => (
                  <li key={link.text}>
                    {link.href.startsWith('http') ? (
                      <a href={link.href} className="transition-colors hover:text-fd-primary">
                        {link.text}
                      </a>
                    ) : (
                      <Link href={link.href} className="transition-colors hover:text-fd-primary">
                        {link.text}
                      </Link>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </footer>
    </div>
  );
}
