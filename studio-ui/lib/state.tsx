"use client";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type Meta } from "./api";

type Studio = {
  meta: Meta | undefined;
  scope: string | null;
  setScope: (s: string | null) => void;
  theme: "light" | "dark";
  toggleTheme: () => void;
};

const Ctx = createContext<Studio | null>(null);

export function useStudio() {
  const c = useContext(Ctx);
  if (!c) throw new Error("outside <Providers>");
  return c;
}

function StudioState({ children }: { children: ReactNode }) {
  const meta = useQuery({ queryKey: ["meta"], queryFn: () => api.get<Meta>("/meta"), staleTime: 60_000 });
  const [scope, setScopeState] = useState<string | null>(null);
  const [theme, setTheme] = useState<"light" | "dark">("light");
  useEffect(() => {
    setTheme(document.documentElement.classList.contains("dark") ? "dark" : "light");
    const saved = localStorage.getItem("studio.scope");
    if (saved) setScopeState(saved === "__global__" ? null : saved);
  }, []);
  useEffect(() => {
    const m = meta.data;
    if (!m) return;
    if (scope && !m.scopes.includes(scope)) setScopeState(m.default_scope);
    else if (!scope && m.default_scope) setScopeState(m.default_scope);
  }, [meta.data, scope]);
  const value = useMemo<Studio>(
    () => ({
      meta: meta.data,
      scope,
      setScope: (s) => {
        setScopeState(s);
        localStorage.setItem("studio.scope", s ?? "__global__");
      },
      theme,
      toggleTheme: () => {
        const next = theme === "dark" ? "light" : "dark";
        setTheme(next);
        document.documentElement.classList.toggle("dark", next === "dark");
        localStorage.setItem("studio.theme", next);
      },
    }),
    [meta.data, scope, theme],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1, staleTime: 30_000 } } }),
  );
  return (
    <QueryClientProvider client={client}>
      <StudioState>{children}</StudioState>
    </QueryClientProvider>
  );
}
