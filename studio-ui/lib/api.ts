// Studio's JSON API: runtime config, fetch helpers and response types.

export const BASE = process.env.NEXT_PUBLIC_STUDIO_BASE ?? "";

type RuntimeConfig = { apiBase: string; basePath: string; title: string };
let configPromise: Promise<RuntimeConfig> | null = null;

export function runtimeConfig(): Promise<RuntimeConfig> {
  if (!configPromise) {
    configPromise = fetch(`${BASE}/config.json`, { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`config.json: ${r.status}`))))
      .catch(() => ({ apiBase: `${BASE}/api`, basePath: BASE, title: "Recensio Studio" }));
  }
  return configPromise;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

type Params = Record<string, string | number | boolean | null | undefined | string[]>;

function qs(params?: Params): string {
  if (!params) return "";
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === null || v === undefined || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => x && u.append(k, x));
    else u.append(k, String(v));
  }
  const s = u.toString();
  return s ? `?${s}` : "";
}

async function call<T>(method: string, path: string, params?: Params, body?: unknown): Promise<T> {
  const { apiBase } = await runtimeConfig();
  const r = await fetch(`${apiBase}${path}${qs(params)}`, {
    method,
    credentials: "same-origin",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const j = await r.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch {}
    throw new ApiError(r.status, detail);
  }
  return r.json() as Promise<T>;
}

export const api = {
  get: <T,>(path: string, params?: Params) => call<T>("GET", path, params),
  post: <T,>(path: string, body?: unknown, params?: Params) => call<T>("POST", path, params, body ?? {}),
};

// -- types ---------------------------------------------------------------------

export type Meta = {
  title: string;
  version: string;
  read_only: boolean;
  can_write: boolean;
  role: "viewer" | "editor";
  demo: boolean;
  store: string;
  scopes: string[];
  default_scope: string | null;
  reports: boolean;
  golden: boolean;
  graph_sources: string[];
  presets: string[];
  dense: string;
  attention: string;
  today: string;
  range?: { earliest: string | null; latest: string | null; first_recorded: string | null; last_recorded: string | null };
};

export type Pin = { id: string; version_id: string; document_id: string; reason: string; ref: string | null; created_at: string };

export type Version = {
  id: string;
  document_id: string;
  number: number;
  parents: string[];
  effective_from: string;
  recorded_at: string;
  published_at: string | null;
  author: string;
  note: string;
  source: string;
  status: "draft" | "published" | "withdrawn";
  scope: string | null;
  added: number;
  removed: number;
  moved: number;
  withdrawn_at: string | null;
  withdrawn_reason: string | null;
  withdrawn_by: string | null;
  metadata: Record<string, unknown>;
  compacted: Record<string, unknown> | null;
  pins?: Pin[];
  future?: boolean;
};

export type DocumentT = {
  id: string;
  key: string;
  title: string;
  kind: string;
  scope: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
};

export type DocItem = {
  id: string;
  key: string;
  title: string;
  kind: string;
  scope: string | null;
  metadata: Record<string, unknown>;
  versions: number;
  drafts: number;
  withdrawn: number;
  overlays: number;
  pins: number;
  head: { id: string; number: number; effective_from: string } | null;
  in_force?: { id: string; number: number; effective_from: string } | null;
  latest_effective: string | null;
  future: boolean;
  attention: boolean;
  updated_at: string;
};

export type DocDetail = {
  document: DocumentT;
  versions: Version[];
  head_id: string | null;
  pins: Pin[];
  tombstones: unknown[];
};

export type SegmentView = {
  segment_id: string;
  text: string;
  key: string | null;
  order_key: string;
  since_version_id: string;
  since_number: number | null;
  since_effective_from: string | null;
};

export type Resolution = {
  document: DocumentT;
  version: Version;
  segments: SegmentView[];
  as_of: string | null;
  scope: string | null;
  known_at: string | null;
  merged_with: Version | null;
  conflict: boolean;
  compacted: boolean;
};

export type DiffT = {
  from: Version;
  to: Version;
  a: SegmentView[];
  b: SegmentView[];
  added: string[];
  removed: string[];
  moved: string[];
  unchanged: number;
};

export type ChannelRank = Record<string, { rank: number; score: number }>;

export type HitT = {
  id: string;
  text: string;
  score: number;
  why: string[];
  paths: [string, string, string][];
  channel_scores: Record<string, number>;
  document_id: string;
  document_key: string;
  segment_id: string;
  version_id: string;
  version_number: number | null;
  valid_from: string | null;
  valid_to: string | null;
  scope: string | null;
  metadata: Record<string, unknown>;
  rank: number;
  fused_rank: number | null;
  channels: ChannelRank;
  duplicate_of: number | null;
  duplicate_exact: boolean;
};

export type DroppedT = HitT & { reason: string };

export type Explain = {
  preset: string;
  query: string;
  k: number;
  as_of: string | null;
  known_at: string | null;
  scope: string | null;
  entities: string[];
  corpus: { records: number; documents: number };
  channels: { name: string; seeded: boolean; config: Record<string, unknown>; returned: number; ms: number }[];
  fusion: { kind: string; k: number; weights: Record<string, number>; pin_exact: boolean };
  filter: string;
  oversample: number;
  max_rounds: number;
  rounds: { limit: number; fused: number; kept: number; dropped: number; saturated: boolean; seeds: number }[];
  dropped_by_reason: Record<string, number>;
  reranked: boolean;
  stages_ms: Record<string, number>;
  dense: string;
};

export type SearchResult = { hits: HitT[]; dropped: DroppedT[]; explain: Explain; warnings: string[] };

export type SearchParams = {
  query: string;
  as_of?: string | null;
  known_at?: string | null;
  scope?: string | null;
  k: number;
  preset: string;
};

export type Overview = {
  counts: Record<string, number | string>;
  storage: {
    bytes: number;
    growth_per_week: number;
    alerts: { document: string | null; kind: string; detail: string }[];
    by_document: { id: string; key: string; versions: number; segments: number; snapshots: number; bytes: number; pinned: number }[];
  };
  events: {
    kind: "publish" | "withdraw" | "draft";
    at: string;
    document_id: string;
    document_key: string;
    version_id: string;
    version: number;
    effective_from: string;
    scope: string | null;
    note: string;
    author: string;
    reason?: string;
    by?: string;
  }[];
  attention: { document_id: string; document_key: string; matches: { where: string; version: number | null; text: string }[] }[];
  attention_rule: string;
  empty: { document_id: string; document_key: string; title: string; reason: string }[];
  orphans: { count: number; sample: { segment_id: string; text: string }[] };
};

export type TimelineItem = {
  document_id: string;
  document_key: string;
  title: string;
  kind: string;
  version_id: string;
  number: number;
  parent_id: string | null;
  parents: string[];
  effective_from: string;
  published_at: string | null;
  recorded_at: string;
  withdrawn_at: string | null;
  status: Version["status"];
  scope: string | null;
  note: string;
  added: number;
  removed: number;
  moved: number;
  future: boolean;
};

export type GraphNode = {
  id: string;
  label: string;
  kind: string;
  hops: number;
  text?: string;
  document_key?: string;
  document_id?: string;
  version_number?: number;
};
export type GraphEdge = {
  id: string;
  src: string;
  dst: string;
  relation: string;
  record_id: string;
  scope: string | null;
  valid_from: string | null;
  valid_to: string | null;
};

export type RefPart = { label: string; value: string };
export type AuditPin = {
  id: string;
  created_at: string;
  reason: string;
  ref: string | null;
  ref_parts: RefPart[];
  document: { id: string; key: string; title: string };
  version: { id: string; number: number | null; effective_from?: string; published_at?: string | null; status?: string; parent_id?: string | null; note?: string };
  now: { status: string; version_id: string | null; number: number | null; effective_from: string | null };
};
export type Audit = {
  total: number;
  count: number;
  hidden_by_known_at: number;
  grouping: "ref" | "none";
  pins: AuditPin[];
  groups: { ref: string | null; ref_parts: RefPart[]; pins: string[]; first_at: string; last_at: string; documents: number }[];
  documents: { key: string; title: string; pins: number }[];
  tombstones: { id: string; document_key: string; numbers: number[]; into_number: number | null; recorded_from: string; recorded_to: string; reason: string; created_at: string }[];
};
