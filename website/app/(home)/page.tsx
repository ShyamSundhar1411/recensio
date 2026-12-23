import Link from 'next/link';
import type { ReactNode } from 'react';
import { highlight } from 'fumadocs-core/highlight';
import { Logo } from '@/components/logo';
import { AgentArt, FlowArt, LedgerArt } from '@/components/home/iso-art';
import { CopyButton } from '@/components/home/copy-button';
import { LedgerDemo } from '@/components/home/ledger-demo';
import { Reveal } from '@/components/home/reveal';
import { SceneFrame } from '@/components/home/scene-frame';
import { Sky } from '@/components/home/sky';
import { SmoothScroll } from '@/components/home/smooth-scroll';
import { repoUrl, tagline } from '@/lib/shared';
import '@/components/home/home.css';

/**
 * TOPPLE SCENE: the interactive "how it works" scene, the same one docs/index.md embeds.
 * Set to undefined to hide its section.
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
    body: 'An MCP server exposes search as of a date, what changed, impact and attest as tools, read-only by default.',
    art: <AgentArt />,
  },
];

const FOOTER = [
  {
    title: 'Guides',
    links: [
      { text: 'Overview', href: '/docs' },
      { text: 'Concepts', href: '/docs/concepts' },
      { text: 'Integrating with your RAG', href: '/docs/integration' },
      { text: 'For agents', href: '/docs/agents' },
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

const WRAP = 'mx-auto w-full max-w-[1188px] px-5 sm:px-6';

function SectionHead({
  eyebrow,
  title,
  body,
  action,
}: {
  eyebrow: string;
  title: ReactNode;
  body: ReactNode;
  action?: ReactNode;
}) {
  return (
    <Reveal className="grid gap-5 lg:grid-cols-12 lg:items-end lg:gap-8">
      <div className="lg:col-span-6">
        <p className="text-[13px] text-fd-muted-foreground">{eyebrow}</p>
        <h2 className="rc-h2 mt-3 text-[clamp(2.1rem,1.5rem+2vw,3.3rem)] leading-[1.06]">{title}</h2>
      </div>
      <p className="max-w-[34rem] text-[16.5px] leading-relaxed text-fd-muted-foreground lg:col-span-5 lg:col-start-8 lg:pb-1.5">
        {body}
      </p>
      {action ? <div className="lg:col-span-12">{action}</div> : null}
    </Reveal>
  );
}

export default function HomePage() {
  return (
    <div className="flex flex-1 flex-col">
      <SmoothScroll />

      {/* hero: a full-bleed sky, the nav floating over it */}
      <section className="rc-hero-bg relative -mt-14 h-[100svh] max-h-[920px] min-h-[620px] overflow-hidden">
        <Sky variant="hero" className="absolute inset-0 size-full" />
        <div className={`${WRAP} relative flex h-full flex-col justify-end pb-[calc(8vh+3rem)]`}>
          <div className="rc-hero-in max-w-[60rem] text-fd-foreground">
            <p className="flex items-center gap-2 text-[13.5px] opacity-80">
              <Logo className="size-[0.95em]" />
              Recensio · open source, MIT licensed
            </p>
            <h1 className="rc-display mt-4 text-[clamp(2.7rem,1.6rem+3.9vw,4.7rem)] leading-[1.02]">
              A temporal knowledge base
              <br className="max-sm:hidden" /> for AI agents.
            </h1>
            <p className="mt-5 max-w-[34rem] text-[17px] leading-relaxed opacity-80 sm:text-[18px]">
              Every document keeps its full history as small changes, and any question can be asked as of any date, on
              top of the RAG you already have.
            </p>
            <div className="mt-8 flex flex-wrap items-center gap-3">
              <Link href="/docs" className="rc-pill rc-pill-dark">
                Read the docs
              </Link>
              <a href={repoUrl} className="rc-pill rc-pill-glass">
                <GitHubIcon />
                GitHub
              </a>
            </div>
            <div className="rc-install mt-6 inline-flex items-center gap-3 rounded-full py-1.5 pl-4 pr-2 font-mono text-[12.5px]">
              <span>
                <span className="opacity-50">$</span> pip install recensio
              </span>
              <CopyButton text="pip install recensio" className="grid size-7 place-items-center rounded-full" />
            </div>
          </div>
        </div>
      </section>

      {/* the page rises over the sky */}
      <div className="relative z-10 -mt-7 rounded-t-[28px] bg-fd-background">
        {/* the ledger */}
        <section className={`${WRAP} pt-24 sm:pt-32`}>
          <SectionHead
            eyebrow="The ledger"
            title={
              <>
                Every version,
                <br className="max-sm:hidden" /> on two timelines
              </>
            }
            body={
              <>
                Each version records when it applies and when it was learned, and stores only the segments it changed.
                Time is settled before the agent sees anything: it receives one grounded, time-consistent snapshot
                instead of mixed versions.
              </>
            }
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
            eyebrow="Under the hood"
            title={
              <>
                The ledger is the
                <br className="max-sm:hidden" /> source of truth
              </>
            }
            body="Keep your chunker, vector store and retriever. Their indexes are derived from the ledger and can be rebuilt from it with replay."
          />
          <div className="mt-12 grid gap-8 sm:mt-16 md:grid-cols-3 md:gap-5">
            {HOOD.map((card, i) => (
              <Reveal key={card.title} delay={i * 90}>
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

        {/* the interactive scene */}
        {TOPPLE_SCENE_URL ? (
          <section className={`${WRAP} pt-28 sm:pt-40`}>
            <SectionHead
              eyebrow="How it works"
              title={
                <>
                  Follow one document
                  <br className="max-sm:hidden" /> through time
                </>
              }
              body="A revised policy arrives, an unchanged copy stores nothing, a question is asked as of last year, and a correction is learned later. Play the scene or step through it."
            />
            <Reveal className="rc-scene-frame mt-12 rounded-[26px] p-2 sm:mt-16 sm:p-8 lg:p-10" delay={80}>
              <SceneFrame src={TOPPLE_SCENE_URL} title="How Recensio works, as an interactive scene" />
            </Reveal>
          </section>
        ) : null}

        {/* quickstart */}
        <section className={`${WRAP} pt-28 sm:pt-40`}>
          <SectionHead
            eyebrow="Quickstart"
            title={
              <>
                One question, asked
                <br className="max-sm:hidden" /> as of two dates
              </>
            }
            body="Create a document, ingest a revision, and search before and after it takes effect. The core depends only on pydantic; Python 3.11 or later."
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
              <div className="px-5 py-4">
                <Code code={QUICKSTART} lang="python" />
              </div>
            </div>
            <div className="flex min-w-0 flex-col gap-4 lg:col-span-5">
              <div className="rc-code overflow-hidden rounded-[18px]">
                <div className="rc-code-head flex items-center justify-between px-5 py-2 font-mono text-[11.5px]">
                  terminal
                  <CopyButton text="pip install recensio" className="grid size-7 place-items-center rounded-full opacity-70 hover:opacity-100" />
                </div>
                <div className="px-5 py-4">
                  <Code code="pip install recensio" lang="bash" />
                </div>
              </div>
              <div className="rc-code flex-1 overflow-hidden rounded-[18px]">
                <div className="rc-code-head px-5 py-[15px] font-mono text-[11.5px]">output</div>
                <div className="px-5 py-4">
                  <Code code={OUTPUT} lang="text" />
                </div>
              </div>
            </div>
          </Reveal>
        </section>

        {/* closing band */}
        <section className={`${WRAP} pb-10 pt-28 sm:pt-40`}>
          <Reveal className="rc-band-bg relative overflow-hidden rounded-[26px]">
            <Sky variant="band" className="absolute inset-0 size-full" seed={7} />
            <div className="relative flex min-h-[380px] flex-col items-center justify-center px-6 py-20 text-center sm:min-h-[440px]">
              <Logo className="size-9" />
              <h2 className="rc-h2 mt-6 max-w-[18ch] text-[clamp(2rem,1.4rem+2.2vw,3.2rem)] leading-[1.06] text-fd-foreground">
                Time is settled before the agent sees anything.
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
    </div>
  );
}
