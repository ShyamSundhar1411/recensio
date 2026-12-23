export const fmtDate = (d?: string | null) => (d ? d.slice(0, 10) : "—");
export const fmtTime = (d?: string | null) => (d ? d.replace("T", " ").slice(0, 16) : "—");
export function fmtBytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}
export const short = (id?: string | null, n = 8) => (id ? id.slice(0, n) : "");
export const num = (v: number | null | undefined, digits = 3) =>
  v === null || v === undefined ? "—" : Number.isInteger(v) ? String(v) : v.toFixed(digits);
export const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`);
export function todayISO() {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}
export function addDays(iso: string, days: number) {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}
export function dayNumber(iso: string) {
  return Math.round(new Date(`${iso}T00:00:00Z`).getTime() / 86400000);
}
export function fromDayNumber(n: number) {
  return new Date(n * 86400000).toISOString().slice(0, 10);
}
