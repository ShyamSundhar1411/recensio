"use client";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useStudio } from "@/lib/state";
import { useTime } from "@/lib/time";
import { AsOfRail, Hourglass, KnownAtToggle } from "./rail";
import { Kbd, Select, cx } from "./ui";

type Item = { href: string; label: string; key: string; icon: string; time: "both" | "as_of" | "none" };
const SECTIONS: { title: string; items: Item[] }[] = [
  {
    title: "Ledger",
    items: [
      { href: "/", label: "Overview", key: "o", icon: "M2.5 2.5h4.5v4.5H2.5z M9 2.5h4.5v4.5H9z M2.5 9h4.5v4.5H2.5z M9 9h4.5v4.5H9z", time: "both" },
      { href: "/documents/", label: "Documents", key: "d", icon: "M4 2.5h5l3 3v8H4z M9 2.5v3h3", time: "both" },
      { href: "/timeline/", label: "Timeline", key: "t", icon: "M2 8h12 M4.5 5.5v5 M8 4v8 M11.5 6v4", time: "both" },
      { href: "/audit/", label: "Audit", key: "a", icon: "M8 2l5 2v4c0 3-2.2 5-5 6-2.8-1-5-3-5-6V4z M5.8 8l1.6 1.6L10.4 6.6", time: "both" },
    ],
  },
  {
    title: "Explore",
    items: [
      { href: "/graph/", label: "Graph", key: "g", icon: "M4 4.5a1.5 1.5 0 1 0 0 .01 M12 4.5a1.5 1.5 0 1 0 0 .01 M8 12a1.5 1.5 0 1 0 0 .01 M5.3 5.3 7.2 10.6 M10.7 5.3 8.8 10.6 M5.5 4.5h5", time: "as_of" },
      { href: "/playground/", label: "Retrieval", key: "r", icon: "M7 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z M10 10l3.5 3.5", time: "both" },
      { href: "/impact/", label: "Impact", key: "i", icon: "M8 2v3 M8 11v3 M2 8h3 M11 8h3 M8 6a2 2 0 1 0 0 4 2 2 0 0 0 0-4z", time: "none" },
    ],
  },
  {
    title: "Measure",
    items: [{ href: "/quality/", label: "Quality", key: "q", icon: "M2.5 13.5h11 M4 11V8 M7 11V5 M10 11V7 M13 11V3.5", time: "none" }],
  },
];
const NAV = SECTIONS.flatMap((s) => s.items);

function typing(e: KeyboardEvent) {
  const t = e.target as HTMLElement | null;
  return !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
}

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 16 16" className="size-[15px] shrink-0" aria-hidden>
      <path d={d} fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const sp = useSearchParams();
  const time = useTime();
  const { meta, scope, setScope, theme, toggleTheme } = useStudio();
  const [help, setHelp] = useState(false);
  const [pending, setPending] = useState(false);
  const [open, setOpen] = useState(false);

  const active = (h: string) => (h === "/" ? pathname === "/" : pathname.startsWith(h.replace(/\/$/, "")));
  const current = NAV.find((n) => active(n.href));
  const timeMode = current?.time ?? "both";
  // the clock travels with you from page to page
  const carry = (h: string) => {
    const u = new URLSearchParams();
    for (const k of ["as_of", "known_at"]) {
      const v = sp.get(k);
      if (v) u.set(k, v);
    }
    const q = u.toString();
    return q ? `${h}?${q}` : h;
  };

  useEffect(() => setOpen(false), [pathname]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || typing(e)) return;
      if (e.key === "?") return setHelp((h) => !h);
      if (e.key === "Escape") return setHelp(false);
      if (e.key === "/") {
        const el = document.querySelector<HTMLInputElement>("[data-search]");
        if (el) {
          e.preventDefault();
          el.focus();
          el.select();
        }
        return;
      }
      if (pending) {
        const item = NAV.find((n) => n.key === e.key);
        setPending(false);
        if (item) router.push(carry(item.href));
        return;
      }
      if (e.key === "g") {
        setPending(true);
        clearTimeout(timer);
        timer = setTimeout(() => setPending(false), 1200);
        return;
      }
      if (e.key === "[" || e.key === "]") {
        document.querySelector<HTMLInputElement>(".rail-input")?.focus();
        return;
      }
      if (e.key === ".") time.set({ as_of: null });
      if (e.key === "\\") toggleTheme();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, router, toggleTheme, sp]);

  const sidebar = (
    <nav aria-label="Studio" className="flex h-full w-[212px] shrink-0 flex-col border-r border-line bg-panel">
      <Link href={carry("/")} className="flex h-[60px] items-center gap-2.5 border-b border-line px-4">
        <Hourglass className="size-[22px]" />
        <span className="leading-none">
          <span className="serif block text-[19px]">Recensio</span>
          <span className="mt-0.5 block font-mono text-[9.5px] uppercase tracking-[0.14em] text-faint">Studio{meta ? ` · v${meta.version}` : ""}</span>
        </span>
      </Link>
      <div className="flex-1 overflow-auto scroll-thin px-3 py-3">
        {SECTIONS.map((s, i) => (
          <div key={s.title} className={cx(i > 0 && "mt-4")}>
            <div className="mb-1 flex items-center gap-2 px-2 font-mono text-[10px] uppercase tracking-[0.12em] text-faint">
              <span className="text-brand">§ 0{i + 1}</span>
              {s.title}
            </div>
            <ul className="space-y-px">
              {s.items.map((n) => (
                <li key={n.href}>
                  <Link
                    href={carry(n.href)}
                    aria-current={active(n.href) ? "page" : undefined}
                    className={cx(
                      "relative flex h-[30px] items-center gap-2.5 rounded-md px-2 text-[13px] transition-colors",
                      active(n.href) ? "nav-on bg-sunken font-medium text-fg" : "text-muted hover:bg-sunken hover:text-fg",
                    )}
                  >
                    <Icon d={n.icon} />
                    {n.label}
                    <span className="ml-auto font-mono text-[10px] text-faint opacity-0 transition-opacity group-hover:opacity-100 [nav:hover_&]:opacity-100">g {n.key}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="space-y-2 border-t border-line px-4 py-3 text-[11px] text-muted">
        {meta && (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="flex items-center gap-1.5">
              <span className={cx("size-1.5 rounded-full", meta.read_only ? "bg-add" : "bg-warn")} />
              {meta.read_only ? "read-only" : "writes on"}
            </span>
            <span className="text-faint">·</span>
            <span className="font-mono">{meta.store}</span>
            {meta.demo && (
              <>
                <span className="text-faint">·</span>
                <span className="text-brand">demo</span>
              </>
            )}
          </div>
        )}
        <div className="flex items-center justify-between">
          <button onClick={() => setHelp(true)} className="flex items-center gap-1 hover:text-fg cursor-pointer">
            <Kbd>?</Kbd> shortcuts
          </button>
          <button
            onClick={toggleTheme}
            title="Toggle theme (\\)"
            aria-label="Toggle theme"
            className="grid size-7 place-items-center rounded-md text-muted hover:bg-sunken hover:text-fg cursor-pointer"
          >
            <svg viewBox="0 0 16 16" className="size-[15px]" aria-hidden>
              {theme === "dark" ? (
                <path d="M8 3.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9z M8 1v1 M8 14v1 M1 8h1 M14 8h1" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinecap="round" />
              ) : (
                <path d="M13 9.5A5.5 5.5 0 0 1 6.5 3a5.5 5.5 0 1 0 6.5 6.5z" fill="none" stroke="currentColor" strokeWidth="1.25" strokeLinejoin="round" />
              )}
            </svg>
          </button>
        </div>
      </div>
    </nav>
  );

  return (
    <div className="flex h-screen min-h-0">
      <div className="max-lg:hidden">{sidebar}</div>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden" onClick={() => setOpen(false)}>
          <div className="absolute inset-0 bg-black/30" />
          <div className="relative h-full w-fit" onClick={(e) => e.stopPropagation()}>
            {sidebar}
          </div>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b border-line bg-panel px-4 py-2 xl:h-[60px] xl:flex-nowrap xl:py-0">
          <button onClick={() => setOpen(true)} aria-label="Open navigation" className="grid size-7 place-items-center rounded-md text-muted hover:bg-sunken lg:hidden cursor-pointer">
            <Icon d="M2.5 4.5h11 M2.5 8h11 M2.5 11.5h11" />
          </button>
          <div className="flex min-w-0 items-baseline gap-2">
            <h1 className="serif truncate text-[22px] leading-none">{current?.label ?? "Studio"}</h1>
            {pending && <span className="text-[11px] text-faint">go to…</span>}
          </div>
          <div className="order-last flex min-w-0 basis-full items-center gap-3 xl:order-none xl:ml-4 xl:basis-auto xl:flex-1">
            <AsOfRail disabled={timeMode === "none"} note="This page does not depend on the date" />
            <KnownAtToggle disabled={timeMode !== "both"} />
          </div>
          <label className="ml-auto flex items-center gap-1.5 text-[11px] text-faint xl:ml-0">
            scope
            <Select
              aria-label="Scope"
              value={scope ?? ""}
              onChange={(e) => setScope(e.target.value || null)}
              className="h-6 max-w-[140px] rounded-full text-[12px]"
            >
              {(!meta || meta.default_scope === null) && <option value="">global</option>}
              {meta?.scopes.map((s) => (
                <option key={s} value={s}>
                  {s.length > 18 ? `${s.slice(0, 8)}…${s.slice(-6)}` : s}
                </option>
              ))}
            </Select>
          </label>
        </header>
        <main key={pathname} className="min-h-0 flex-1 overflow-auto scroll-thin">
          {children}
        </main>
      </div>
      {help && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/40" onClick={() => setHelp(false)}>
          <div role="dialog" aria-label="Keyboard shortcuts" className="rise w-[380px] rounded-xl border border-line bg-panel p-5 text-[13px] shadow-xl" onClick={(e) => e.stopPropagation()}>
            <div className="serif mb-3 text-[22px]">Keyboard</div>
            <ul className="space-y-1.5">
              {NAV.map((n) => (
                <li key={n.key} className="flex justify-between">
                  {n.label}
                  <span>
                    <Kbd>g</Kbd> <Kbd>{n.key}</Kbd>
                  </span>
                </li>
              ))}
              <li className="flex justify-between border-t border-line pt-1.5">Focus the as-of rail, then ← →<span><Kbd>[</Kbd></span></li>
              <li className="flex justify-between">Back to today<Kbd>.</Kbd></li>
              <li className="flex justify-between">Focus search<Kbd>/</Kbd></li>
              <li className="flex justify-between">Next / previous row<span><Kbd>j</Kbd> <Kbd>k</Kbd></span></li>
              <li className="flex justify-between">Open row<Kbd>Enter</Kbd></li>
              <li className="flex justify-between">Toggle theme<Kbd>\</Kbd></li>
              <li className="flex justify-between">This help<Kbd>?</Kbd></li>
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}
