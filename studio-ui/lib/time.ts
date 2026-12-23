"use client";
// The console's clock: one as_of (valid time) and one known_at (transaction time) in the URL,
// shared by every page. as_of absent means today; known_at absent means now, "then" means
// "as known at the end of the as_of day", anything else is a UTC datetime.
import { useParams } from "./url";
import { todayISO } from "./format";

export type Time = {
  /** the as_of in the URL, or "" for today */
  raw: string;
  asOf: string;
  knownAt: string;
  /** the known_at to send to the API (ISO, UTC) or null for now */
  knownAtISO: string | null;
  isToday: boolean;
  set: (patch: { as_of?: string | null; known_at?: string | null }) => void;
};

export function knownAtISO(knownAt: string, asOf: string): string | null {
  if (!knownAt) return null;
  if (knownAt === "then") return `${asOf}T23:59:59Z`;
  return `${knownAt.length === 16 ? `${knownAt}:00` : knownAt}Z`;
}

export function useTime(): Time {
  const { get, set } = useParams();
  const raw = get("as_of");
  const today = todayISO();
  const asOf = raw || today;
  const knownAt = get("known_at");
  return {
    raw,
    asOf,
    knownAt,
    knownAtISO: knownAtISO(knownAt, asOf),
    isToday: asOf === today,
    set: (patch) => set({ ...patch, ...(patch.as_of === today ? { as_of: null } : {}) }),
  };
}

/** Status of a version on the rail's date, as the landing names them. */
export type VStatus = "in force" | "superseded" | "scheduled" | "not learned yet" | "withdrawn" | "draft";

type Dated = {
  document_id: string;
  version_id?: string;
  id?: string;
  number: number;
  effective_from: string;
  published_at: string | null;
  withdrawn_at: string | null;
  status: string;
  scope: string | null;
};

/** A version's standing on a date, as known at a time: the rule Recensio resolves by (an
 * approximation for overlays and merges, which the resolve endpoint handles exactly). */
export function statuses<T extends Dated>(items: T[], asOf: string, knownAt: string | null, scope: string | null) {
  const k = knownAt ? Date.parse(knownAt) : Infinity;
  const known = (v: T) => !!v.published_at && Date.parse(v.published_at) <= k;
  const gone = (v: T) => !!v.withdrawn_at && Date.parse(v.withdrawn_at) <= k;
  const inForce = new Map<string, T>();
  for (const v of items) {
    if (v.scope && v.scope !== scope) continue;
    if (v.status === "draft" || !known(v) || gone(v) || v.effective_from > asOf) continue;
    const cur = inForce.get(v.document_id);
    const rank = (x: T) => `${x.scope ? 1 : 0}${x.effective_from}${String(x.number).padStart(6, "0")}`;
    if (!cur || rank(v) > rank(cur)) inForce.set(v.document_id, v);
  }
  const status = (v: T): VStatus => {
    if (v.status === "draft") return "draft";
    if (gone(v)) return "withdrawn";
    if (!known(v)) return "not learned yet";
    if (v.effective_from > asOf) return "scheduled";
    const cur = inForce.get(v.document_id);
    return cur && (cur.version_id ?? cur.id) === (v.version_id ?? v.id) ? "in force" : "superseded";
  };
  return { inForce, status };
}
