"use client";
// A small component layer: native elements, Tailwind, accessible defaults.
import { useEffect, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from "react";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

type Tone = "neutral" | "accent" | "add" | "del" | "warn" | "draft" | "pin";
const tones: Record<Tone, string> = {
  neutral: "bg-sunken text-muted border-line",
  accent: "bg-accent-soft text-accent border-transparent",
  add: "bg-add-soft text-add border-transparent",
  del: "bg-del-soft text-del border-transparent",
  warn: "bg-warn-soft text-warn border-transparent",
  draft: "bg-draft-soft text-draft border-transparent",
  pin: "bg-pin-soft text-pin border-transparent",
};

export function Badge({ tone = "neutral", children, title, className }: { tone?: Tone; children: ReactNode; title?: string; className?: string }) {
  return (
    <span title={title} className={cx("inline-flex items-center gap-1 rounded border px-1.5 py-px text-[11px] leading-4 font-medium whitespace-nowrap", tones[tone], className)}>
      {children}
    </span>
  );
}

export function Button({ variant = "default", size = "md", className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "default" | "primary" | "ghost" | "danger"; size?: "sm" | "md" }) {
  const v = {
    default: "bg-panel border-line-strong hover:bg-sunken text-fg",
    primary: "bg-accent border-accent text-white hover:opacity-90",
    ghost: "bg-transparent border-transparent hover:bg-sunken text-muted hover:text-fg",
    danger: "bg-del border-del text-white hover:opacity-90",
  }[variant];
  return (
    <button
      {...p}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-md border font-medium disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer",
        size === "sm" ? "h-6 px-2 text-[12px]" : "h-7 px-2.5 text-[13px]",
        v,
        className,
      )}
    />
  );
}

export const inputCls =
  "h-7 rounded-md border border-line-strong bg-panel px-2 text-[13px] text-fg placeholder:text-faint focus:border-accent focus:outline-none";

export function Input({ className, ...p }: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...p} className={cx(inputCls, className)} />;
}

export function Select({ className, children, ...p }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select {...p} className={cx(inputCls, "pr-6", className)}>
      {children}
    </select>
  );
}

export function Field({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return (
    <label className={cx("flex flex-col gap-1", className)}>
      <span className="text-[11px] font-medium uppercase tracking-wide text-faint">{label}</span>
      {children}
    </label>
  );
}

export function Panel({ title, actions, children, className, bodyClass }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string }) {
  return (
    <section className={cx("rounded-lg border border-line bg-panel", className)}>
      {(title || actions) && (
        <header className="flex h-9 items-center justify-between gap-2 border-b border-line px-3">
          <h2 className="truncate text-[12px] font-semibold text-fg">{title}</h2>
          <div className="flex items-center gap-1.5">{actions}</div>
        </header>
      )}
      <div className={cx("p-3", bodyClass)}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: ReactNode; tone?: Tone }) {
  return (
    <div className="rounded-lg border border-line bg-panel px-3 py-2.5">
      <div className="text-[11px] font-medium uppercase tracking-wide text-faint">{label}</div>
      <div className={cx("mt-0.5 whitespace-nowrap text-[19px] font-semibold tabular-nums", tone === "warn" && "text-warn", tone === "del" && "text-del", tone === "add" && "text-add")}>{value}</div>
      {hint && <div className="text-[11px] text-muted">{hint}</div>}
    </div>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="rounded border border-line-strong bg-sunken px-1 font-mono text-[10px] text-muted">{children}</kbd>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="px-3 py-6 text-center text-[12px] text-muted">{children}</div>;
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 px-3 py-4 text-[12px] text-muted">
      <span className="size-3 animate-spin rounded-full border-2 border-line-strong border-t-accent" />
      {label}…
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <div role="alert" className="rounded-md border border-del/30 bg-del-soft px-3 py-2 text-[12px] text-del">
      {error instanceof Error ? error.message : String(error)}
    </div>
  );
}

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: { value: T; label: ReactNode }[] }) {
  return (
    <div role="tablist" className="inline-flex rounded-md border border-line bg-sunken p-0.5">
      {items.map((i) => (
        <button
          key={i.value}
          role="tab"
          aria-selected={value === i.value}
          onClick={() => onChange(i.value)}
          className={cx(
            "h-6 rounded px-2 text-[12px] font-medium cursor-pointer",
            value === i.value ? "bg-panel text-fg shadow-sm" : "text-muted hover:text-fg",
          )}
        >
          {i.label}
        </button>
      ))}
    </div>
  );
}

/** A modal confirmation on the native <dialog> element (focus trap, Esc). */
export function Confirm({
  open,
  title,
  children,
  confirmLabel,
  danger,
  busy,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      className="m-auto w-[440px] rounded-lg border border-line bg-panel p-0 text-fg shadow-xl backdrop:bg-black/40"
    >
      <div className="border-b border-line px-4 py-3 text-[14px] font-semibold">{title}</div>
      <div className="space-y-3 px-4 py-3 text-[13px]">{children}</div>
      <div className="flex justify-end gap-2 border-t border-line px-4 py-3">
        <Button onClick={onClose}>Cancel</Button>
        <Button variant={danger ? "danger" : "primary"} onClick={onConfirm} disabled={busy}>
          {busy ? "Working…" : confirmLabel}
        </Button>
      </div>
    </dialog>
  );
}

export function StatusBadge({ status, future, pinned }: { status: string; future?: boolean; pinned?: boolean }) {
  return (
    <span className="inline-flex gap-1">
      {status === "draft" && <Badge tone="draft">draft</Badge>}
      {status === "withdrawn" && <Badge tone="del">withdrawn</Badge>}
      {future && status !== "withdrawn" && <Badge tone="warn">future</Badge>}
      {pinned && <Badge tone="pin">pinned</Badge>}
    </span>
  );
}
