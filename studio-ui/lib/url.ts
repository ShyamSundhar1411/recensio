"use client";
// Page state lives in the URL's query string, so every view is linkable.
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback } from "react";

export function useParams() {
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const get = useCallback((k: string, d = "") => sp.get(k) ?? d, [sp]);
  const set = useCallback(
    (patch: Record<string, string | number | null | undefined>, push = false) => {
      const next = new URLSearchParams(sp.toString());
      for (const [k, v] of Object.entries(patch)) {
        if (v === null || v === undefined || v === "") next.delete(k);
        else next.set(k, String(v));
      }
      const q = next.toString();
      const url = `${pathname}${q ? `?${q}` : ""}`;
      if (push) router.push(url, { scroll: false });
      else router.replace(url, { scroll: false });
    },
    [sp, router, pathname],
  );
  return { get, set, sp };
}

/** A link target inside the app (Next's <Link> adds the base path). */
export function href(path: string, params: Record<string, string | number | null | undefined> = {}) {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") u.set(k, String(v));
  const q = u.toString();
  return `${path}${q ? `?${q}` : ""}`;
}
