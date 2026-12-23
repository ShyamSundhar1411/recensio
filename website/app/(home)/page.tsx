import Link from 'next/link';
import { CodeBlock, Pre } from 'fumadocs-ui/components/codeblock';
import { highlight } from 'fumadocs-core/highlight';
import { Logo } from '@/components/logo';
import { Mermaid } from '@/components/mermaid';
import { ToppleEmbed } from '@/components/topple-embed';
import { repoUrl, tagline } from '@/lib/shared';

/**
 * TOPPLE SCENE: the interactive "how it works" scene, the same one docs/index.md embeds.
 * Set to undefined to hide the slot.
 */
const TOPPLE_SCENE_URL: string | undefined =
  'https://topple.shyamsundhar.com/embed/#z=jVfbjts2EH3XVwz0lCDeheW9xsAW2CRF0wJt0iYo0KeAlmibWJl0Scle_33PDKmLvZttXnYtijMcnjlzZtSYptZz-uj29JcutQ3G0d75h5CFdrNR_jCnD65sN9o2gRa6dBtNinbaY6OltQmN8wdySwobVddUrpVd6XBOv9pKP-pAymuqtDc7XdHSuw2ZZkLKVqTh40D_tjo07Mlgqw177bFPBXaoqFKNPs8eTDMnteIAssar5dKUc7xfZlXrFdvO6WIWsmzlXbul4Fpf4tz8S_yRZ0TWVQjClVj97F3Vlo085WRKZ--Wptb0eDelw92024x1HFXiyvn77ufT7bNpb7B1tSkNn_s5_Xq6_RLbU5S1rlbaU95DHhfm1Kx1ugJD0Pi2WdOrnapNRY1h6IHcg3V7K4-v-9tZ54G_CZryP7qfKQLDCWkQw-zqJOjKLJeUf8DftLXk1ce7q-nJxpRu3O7vlPiVV9t1sloZ9n5z6j1RAQjKDwq6xxBZb_mgYtqflIAxiTb5PwChf3qVGDTcd6dLEE8C4h_ENOwuDNqohQpyQLxzMUT1sKL8Fw7-yMTqhkk_WFxwSGKAWMHT_E_59wbc_OY6uDY6BBBzsLq6nUYjrxtvNPJG-cfDwiN7QStfdojFhwGA3o55px8bDtG1uDyyjsdjKt0cHyWVQfk9_0sbF67ps8j7MuH-2U8DS7KB4EfLPY2PVgdyYZlJkwlz8NARI-sZgsWU-KwjgOxL6fJQEF8FAMnFjeocbeLUcBmM3kbw8W4EqGQgqUOedZ7HezJ4OnoeRzfy5HVw9Y5FSpKaDa_4Fl0qUvWttc2zbhHvBfeM4982KOUpLncP5zvAVLG8iGRC_pi4okJf18yLJdIa1eLAmtdu-RrV-SC-ZYukoKKMbdyQAybQKoowJADeOAOBo9ogEmUsKpy1oxPmhV6C3ef0CcJsHqk2VocJOduVZTWBzNBuBk9SB0Heeb1xLNS8XaSGF1VVpSW4s_UB5zhQYVmjZSDEAwoVXlKpzsXE6j3FTEet58hcHd2VtePrQLrXgK1BNOgPtWYQskw1ND2_gpdniQgM4AyiOQJx0mGes3EhxoMBFzX0j1_NTl4lKkefJaqtubum_LrHOX_OyFS15vULrIr16IDLbm1UF2PvM8qLDuEJFRHX_Miyc38px_ZOarcCvksHLs5o2y4QylpXc3pT0FkxIb1coghAM5pNZ9dn04uzaSF-j5wMhXkUFO-7xr5nivU09nFWi5TH_Bl7VF9M1M8o5u7FhAyK1h7yoWRuuWQstTZREmdtDx0drWvWALYrnO2ob8tM0W5rp5iYwn5mwdkesr7FyqJtyDG79pwy6ahqg0GC6H7J53bplOEhzSEp67RWgDYwr4X6tdeqSjHFkmG_4EGQfiJZw7MtNbNEEEqAT_i57DvfpLsQB6o3C83Jj4S_lWQ_keiE4ReETqz8k5MrC_Jvv8_3YvpDhBf_8db5s2YdJ4tYW-KiYnAwaJzcP14wgpWf2gwkjgPJfASQepqXEU-KSyZK4Iul0bBWkLsDmijTAxSKPVCFh0D7tYpKeCy1QRmWH_D2d2m9qJQrFt1O8H1rOaUG-qof0Rcn9KAPe6F6LAfRMZl6JGira1CamwI26i3LJ5RRDt8jRmPhDArMY5xlkWviMCtcjtEys0TA6WJ6VqlDFF0ZkXcFu3btag2FjlwrWw-Ym8iY4olgFFExnmmXR5K5h0q7_ST2O8FgpBbFlfgYTMdkukqK9LTZjvl0gWEPOJnUvQfDk4YsNvL6-kSiTgPfFcAyIhn93ZwEOerU0eJiCqgPnBy1YlHZFc8b9tDF-jvt7MnbJ-QkWLUNa9fE_pmijU5j_UWDWBT38hETukSOaDwrZESAfnqWa5aIGhS23FyBV-QyZFW1XHUgdf8VIpTaewf-i1smDTPGxDfBrCyPEMytJZq9EKZvE9Ay3suiCHmsuaf2TtiSqypyEyWG7fi4ILVw2M5VBk-_tVYL1buvFmDYehu5m27D4i2Bd172Bh8u8qHyDTjFaQS-mhjihEPv3PRFg0qJ7UXq6pzeQVDkM0emF1H9B71NNQA0O-C7TM6KPpNPR9uUz_cR3huOghV96J0CSgIk9v6XJgbZcDGo25Oen79T5YPMdnxUdHg5JnuqLnzByHwpx3NFTtL3XUwS5y4Zf28m6FnCue_TfjIWoNCLs-KKXo1T_jp6fmlMiBsirt-ZECAue2-aBlKImVV7FFcanq5fFqWxCl13KjT73wL_-gztounty-dxq5sMpJSDi1l_8NsfOjjyB2xNX-HyWcAT4XSMImtB9h8';

const QUICKSTART = `from datetime import date
from recensio import Ledger, MemoryStore

ledger = Ledger(MemoryStore())

doc, _ = await ledger.create_document(
    "refund-policy", "Refund policy",
    "Refunds are accepted within 30 days.",
    effective_from=date(2025, 1, 1),
)
# a revision: only the changed line is stored
await ledger.ingest(doc.id, "Refunds are accepted within 14 days.",
                    effective_from=date(2026, 3, 1))

# the same question, asked as of two dates
for as_of in (date(2026, 2, 28), date(2026, 3, 2)):
    hit, = await ledger.search("refund window", k=1, as_of=as_of)
    print(as_of, f"v{hit.version_number}", hit.text)`;

const OUTPUT = `2026-02-28 v1 Refunds are accepted within 30 days.
2026-03-02 v2 Refunds are accepted within 14 days.`;

const ONE_DOCUMENT = `gantt
    title One document over time
    dateFormat YYYY-MM-DD
    axisFormat %b %Y
    section Versions
    v1                          :done,   v1, 2025-01-01, 2025-09-01
    v2 (revision)               :done,   v2, 2025-09-01, 2026-04-01
    v3 (current)                :active, v3, 2026-04-01, 2026-10-01
    v4 (scheduled)              :        v4, 2026-10-01, 2026-12-31
    section Corrections
    fix to v2, learned later    :crit,   c1, 2026-02-01, 2026-04-01`;

const POINTS = [
  {
    title: 'Point in time, bitemporal',
    body: 'resolve(doc, as_of, known_at) answers what applied on a date, and what was believed at one time about another. Scheduled versions resolve on their own date.',
  },
  {
    title: 'Revisions as differences',
    body: 'Each version stores only the segments it added, removed or moved, in a version DAG with branches and three-way merges. A re-wrapped copy stores nothing.',
  },
  {
    title: 'On top of any RAG',
    body: 'Keep your chunker, vector store and retriever. Recensio mirrors records into your index with validity metadata and pushes date filters down, or wraps any retriever.',
  },
  {
    title: 'Built for agents',
    body: 'Every hit carries its version and why it was found. An MCP server exposes search as of a date, history, diff, impact and evidence bundles, read-only by default.',
  },
];

const GUIDES = [
  { title: 'Concepts', href: '/docs/concepts', body: 'Documents, segments, versions, the DAG and resolution.' },
  { title: 'Integrating with your RAG', href: '/docs/integration', body: 'Filter, post-filter or wrap; change sets, sinks and stores.' },
  { title: 'Retrieval', href: '/docs/retrieval', body: 'Exact, BM25, dense and graph channels, fused at a date.' },
  { title: 'Storage growth', href: '/docs/storage', body: 'Snapshots, pins, compaction, archive and tiers.' },
  { title: 'For agents', href: '/docs/agents', body: 'Impact analysis, evidence bundles and the MCP server.' },
  { title: 'Evaluating retrieval', href: '/docs/evaluation', body: 'Golden sets, temporal probes, metrics and CI gates.' },
  { title: 'Query understanding', href: '/docs/query', body: 'Dates, entities and intent, parsed before retrieval.' },
  { title: 'API reference', href: '/docs/reference/ledger', body: 'Every public class and function, from the docstrings.' },
];

async function Code({ code, lang, title }: { code: string; lang: string; title?: string }) {
  const rendered = await highlight(code, {
    lang,
    themes: { light: 'github-light', dark: 'github-dark' },
    components: { pre: (props) => <Pre {...props} /> },
  });
  return (
    <CodeBlock title={title} className="my-0">
      {rendered}
    </CodeBlock>
  );
}

export default function HomePage() {
  return (
    <main className="flex flex-1 flex-col">
      {/* hero */}
      <section className="relative overflow-hidden border-b border-fd-border">
        <div
          aria-hidden
          className="pointer-events-none absolute inset-x-0 -top-40 mx-auto h-80 max-w-3xl rounded-full opacity-20 blur-3xl bg-brand"
        />
        <div className="relative mx-auto grid w-full max-w-6xl gap-12 px-6 py-16 md:py-24 lg:grid-cols-[1fr_1.05fr] lg:items-center">
          <div>
            <div className="flex items-center text-4xl font-semibold tracking-tight md:text-5xl" aria-label="Recensio">
              <Logo className="-mr-[0.06em] size-[1.25em]" />
              <span aria-hidden>ecensio</span>
            </div>
            <h1 className="mt-6 text-3xl font-medium leading-tight tracking-tight md:text-5xl md:leading-[1.08]">
              A <span className="text-brand">temporal</span> knowledge base for AI agents.
            </h1>
            <p className="mt-5 max-w-xl text-base leading-relaxed text-fd-muted-foreground md:text-lg">
              Every document keeps its full history as a chain of small changes, and any question can be asked as of
              any date: what it said then, what changed since, and which version an answer relied on. It runs on top
              of the RAG you already have.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link
                href="/docs"
                className="rounded-full bg-fd-foreground px-5 py-2.5 text-sm font-medium text-fd-background transition-opacity hover:opacity-85"
              >
                Read the docs
              </Link>
              <Link
                href="/docs/reference/ledger"
                className="rounded-full border border-fd-border bg-fd-card px-5 py-2.5 text-sm font-medium transition-colors hover:bg-fd-accent"
              >
                API reference
              </Link>
              <a
                href={repoUrl}
                className="rounded-full border border-fd-border bg-fd-card px-5 py-2.5 text-sm font-medium transition-colors hover:bg-fd-accent"
              >
                GitHub
              </a>
            </div>
            <div className="mt-8 max-w-md">
              <Code code="pip install recensio" lang="bash" />
            </div>
            <p className="mt-3 text-xs text-fd-muted-foreground">
              MIT licensed · Python 3.11+ · the core depends only on pydantic
            </p>
          </div>
          <div className="min-w-0 space-y-3">
            <Code code={QUICKSTART} lang="python" title="quickstart.py" />
            <Code code={OUTPUT} lang="text" title="output" />
          </div>
        </div>
      </section>

      {/* value points */}
      <section className="mx-auto w-full max-w-6xl px-6 py-16 md:py-20">
        <h2 className="max-w-2xl text-2xl font-medium tracking-tight md:text-3xl">
          Time is settled before the agent sees anything.
        </h2>
        <p className="mt-3 max-w-2xl text-fd-muted-foreground">
          Instead of a mix of old and new versions it has to untangle, the agent receives only what was valid at the
          requested time, from one consistent snapshot, each passage tagged with its version and why it was found.
        </p>
        <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {POINTS.map((point) => (
            <div key={point.title} className="rounded-2xl border border-fd-border bg-fd-card p-5">
              <div className="mb-4 h-1 w-8 rounded-full bg-brand" />
              <h3 className="font-medium">{point.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fd-muted-foreground">{point.body}</p>
            </div>
          ))}
        </div>
      </section>

      {/* how it works */}
      <section className="border-y border-fd-border bg-fd-card/50">
        <div className="mx-auto w-full max-w-6xl px-6 py-16 md:py-20">
          <h2 className="text-2xl font-medium tracking-tight md:text-3xl">How it works</h2>
          <p className="mt-3 max-w-2xl text-fd-muted-foreground">
            A typical index keeps only the latest text. Recensio keeps every version, scheduled ones and corrections
            learned later, and answers from the one in force on the date asked about. The ledger is the source of
            truth; your vector and graph indexes are derived from it.
          </p>
          <Mermaid chart={ONE_DOCUMENT} />
        </div>
        {/* TOPPLE SCENE SLOT: renders nothing unless TOPPLE_SCENE_URL is set above. */}
        {TOPPLE_SCENE_URL ? (
          <div className="pb-16 md:pb-20">
            <ToppleEmbed src={TOPPLE_SCENE_URL} title="How Recensio works, as an interactive scene" />
          </div>
        ) : null}
      </section>

      {/* docs */}
      <section className="mx-auto w-full max-w-6xl px-6 py-16 md:py-20">
        <h2 className="text-2xl font-medium tracking-tight md:text-3xl">Read the docs</h2>
        <div className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {GUIDES.map((guide) => (
            <Link
              key={guide.href}
              href={guide.href}
              className="group rounded-2xl border border-fd-border bg-fd-card p-5 transition-colors hover:border-fd-primary/50"
            >
              <h3 className="font-medium group-hover:text-fd-primary">{guide.title}</h3>
              <p className="mt-1.5 text-sm text-fd-muted-foreground">{guide.body}</p>
            </Link>
          ))}
        </div>
      </section>

      <footer className="mt-auto border-t border-fd-border">
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-2 px-6 py-8 text-sm text-fd-muted-foreground sm:flex-row sm:justify-between">
          <p>{tagline} MIT licensed.</p>
          <p>
            <i>recensio</i>: Latin for a critically revised version of a text.
          </p>
        </div>
      </footer>
    </main>
  );
}
