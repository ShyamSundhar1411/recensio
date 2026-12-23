"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useStudio } from "@/lib/state";
import { Badge, Kbd, Select, cx } from "./ui";

const NAV = [
  { href: "/", label: "Overview", key: "o" },
  { href: "/documents/", label: "Documents", key: "d" },
  { href: "/timeline/", label: "Timeline", key: "t" },
  { href: "/graph/", label: "Graph", key: "g" },
  { href: "/playground/", label: "Retrieval", key: "r" },
  { href: "/quality/", label: "Quality", key: "q" },
  { href: "/impact/", label: "Impact", key: "i" },
];

function typing(e: KeyboardEvent) {
  const t = e.target as HTMLElement | null;
  return !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
}

export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { meta, scope, setScope, theme, toggleTheme } = useStudio();
  const [help, setHelp] = useState(false);
  const [pending, setPending] = useState(false);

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
        if (item) router.push(item.href);
        return;
      }
      if (e.key === "g") {
        setPending(true);
        clearTimeout(timer);
        timer = setTimeout(() => setPending(false), 1200);
        return;
      }
      if (e.key === "\\") toggleTheme();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pending, router, toggleTheme]);

  const active = (h: string) => (h === "/" ? pathname === "/" : pathname.startsWith(h.replace(/\/$/, "")));

  return (
    <div className="flex h-screen min-h-0">
      <nav aria-label="Studio" className="flex w-[184px] shrink-0 flex-col border-r border-line bg-panel">
        <div className="flex h-11 items-center gap-2 border-b border-line px-3">
          <span className="grid size-5 place-items-center rounded bg-fg text-[11px] font-bold text-bg">R</span>
          <span className="text-[13px] font-semibold">Studio</span>
          {meta && <span className="ml-auto font-mono text-[10px] text-faint">v{meta.version}</span>}
        </div>
        <ul className="flex-1 space-y-px p-2">
          {NAV.map((n) => (
            <li key={n.href}>
              <Link
                href={n.href}
                aria-current={active(n.href) ? "page" : undefined}
                className={cx(
                  "flex h-7 items-center justify-between rounded-md px-2 text-[13px]",
                  active(n.href) ? "bg-sunken font-medium text-fg" : "text-muted hover:bg-sunken hover:text-fg",
                )}
              >
                {n.label}
                <span className="font-mono text-[10px] text-faint">g {n.key}</span>
              </Link>
            </li>
          ))}
        </ul>
        <div className="space-y-2 border-t border-line p-3 text-[11px] text-muted">
          {meta && (
            <div className="flex flex-wrap gap-1">
              <Badge tone={meta.read_only ? "neutral" : "warn"}>{meta.read_only ? "read-only" : "writes on"}</Badge>
              {meta.demo && <Badge tone="accent">demo</Badge>}
              <Badge>{meta.store}</Badge>
            </div>
          )}
          <button onClick={() => setHelp(true)} className="flex items-center gap-1 hover:text-fg cursor-pointer">
            <Kbd>?</Kbd> shortcuts
          </button>
        </div>
      </nav>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-11 shrink-0 items-center gap-3 border-b border-line bg-panel px-4">
          <div className="text-[13px] font-medium">{NAV.find((n) => active(n.href))?.label ?? "Studio"}</div>
          {pending && <span className="text-[11px] text-faint">go to…</span>}
          <div className="ml-auto flex items-center gap-2">
            <label className="flex items-center gap-1.5 text-[12px] text-muted">
              Scope
              <Select
                aria-label="Scope"
                value={scope ?? ""}
                onChange={(e) => setScope(e.target.value || null)}
                className="h-6 text-[12px]"
              >
                {(!meta || meta.default_scope === null) && <option value="">global</option>}
                {meta?.scopes.map((s) => (
                  <option key={s} value={s}>
                    {s.length > 18 ? `${s.slice(0, 8)}…${s.slice(-6)}` : s}
                  </option>
                ))}
              </Select>
            </label>
            <button
              onClick={toggleTheme}
              title="Toggle theme (\\)"
              aria-label="Toggle theme"
              className="grid size-7 place-items-center rounded-md text-muted hover:bg-sunken hover:text-fg cursor-pointer"
            >
              {theme === "dark" ? "☀" : "☾"}
            </button>
          </div>
        </header>
        <main className="min-h-0 flex-1 overflow-auto scroll-thin">{children}</main>
      </div>
      {help && (
        <div className="fixed inset-0 z-50 grid place-items-center bg-black/40" onClick={() => setHelp(false)}>
          <div role="dialog" aria-label="Keyboard shortcuts" className="w-[360px] rounded-lg border border-line bg-panel p-4 text-[13px]" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 font-semibold">Keyboard shortcuts</div>
            <ul className="space-y-1.5">
              {NAV.map((n) => (
                <li key={n.key} className="flex justify-between">
                  {n.label}
                  <span><Kbd>g</Kbd> <Kbd>{n.key}</Kbd></span>
                </li>
              ))}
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
